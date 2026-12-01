#!/usr/bin/env python3

import argparse
import json
import logging
import os
import re
import shlex
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)

def check_type(item, check_type, message):
    if not isinstance(item, check_type):
        raise TypeError(message)

def check_val(result, message):
    if not result:
        raise ValueError(message)

class InvalidSpecException(Exception):
    pass

class SpecSession():
    def __init__(self, spec, dockerfile, custom_opts, allow_shell, mode, expanded_dockerfile):

        self.spec = spec
        self.dockerfile = dockerfile
        self.custom_opts = custom_opts
        self.allow_shell = allow_shell
        self.mode = mode
        self.expanded_dockerfile = expanded_dockerfile

        self.engine = "docker"
        self.shell = False
        self.image_opts = ""
        self.run_opts = ""
        self.build_opts = ""
        self.docker_image = ""

        # Configure environment variables for subprocesses
        self.env = os.environ.copy()
        self.env["DFBAR_DOCKER_DIR"] = spec
        self.env["DFBAR_DOCKERFILE"] = dockerfile
        self.env["DFBAR_USER_ID"] = str(os.getuid())
        self.env["DFBAR_GROUP_ID"] = str(os.getgid())
        self.env["DFBAR_CWD"] = os.getcwd()

    def parse_options(self, lines):

        # Check incoming arguments
        check_type(lines, list, "Invalid type for lines argument")
        for line in lines:
            check_type(line, str, "Invalid type for lines member. Must be str")

        # Look for any of the Dockerfile options affecting the build or run.
        # Each directive keyword is followed by a negative lookahead for a
        # word character so a comment like "# BUILD_OPTSOMETHING" or
        # "# USE_SHELLING" is not misread as the directive it merely starts with
        for line in lines:
            # Append any build options for this Dockerfile
            match = re.search(r"^\s*#\s*BUILD_OPTS(?![A-Za-z0-9_])\s*(.*)", line)
            if match is not None:
                self.build_opts = f"{self.build_opts} {match.groups()[0]}"
                continue

            # Append any run options for this Dockerfile
            match = re.search(r"^\s*#\s*RUN_OPTS(?![A-Za-z0-9_])\s*(.*)", line)
            if match is not None:
                self.run_opts = f"{self.run_opts} {match.groups()[0]}"
                continue

            # Append any image options for this Dockerfile
            match = re.search(r"^\s*#\s*IMAGE_OPTS(?![A-Za-z0-9_])\s*(.*)", line)
            if match is not None:
                self.image_opts = f"{self.image_opts} {match.groups()[0]}"
                continue

            # Enable shell parsing for this Dockerfile, failing if the caller
            # has not explicitly allowed it
            match = re.search(r"^\s*#\s*USE_SHELL(?![A-Za-z0-9_])\s*(.*)", line)
            if match is not None:
                if not self.allow_shell:
                    raise Exception(
                        "Dockerfile requires shell parsing, but shell parsing not allowed"
                    )

                self.shell = True
                continue

            # Override the container engine, validating it is a supported choice
            match = re.search(r"^\s*#\s*ENGINE(?![A-Za-z0-9_])\s*(.*)", line)
            if match is not None:
                engine_opt = match.groups()[0].strip()
                if engine_opt not in ["docker", "podman"]:
                    raise Exception("Unsupported engine. Must be podman or docker")

                self.engine = engine_opt
                continue

            # Mode-specific directives only apply when a mode has been set
            if self.mode is not None and self.mode != "":
                # Append any mode-specific build options for this Dockerfile
                match = re.search(
                    r"^\s*#\s*" + self.mode + r"_BUILD_OPTS(?![A-Za-z0-9_])\s*(.*)", line
                )
                if match is not None:
                    self.build_opts = f"{self.build_opts} {match.groups()[0]}"
                    continue

                # Append any mode-specific run options for this Dockerfile
                match = re.search(
                    r"^\s*#\s*" + self.mode + r"_RUN_OPTS(?![A-Za-z0-9_])\s*(.*)", line
                )
                if match is not None:
                    self.run_opts = f"{self.run_opts} {match.groups()[0]}"
                    continue

                # Append any mode-specific image options for this Dockerfile
                match = re.search(
                    r"^\s*#\s*" + self.mode + r"_IMAGE_OPTS(?![A-Za-z0-9_])\s*(.*)", line
                )
                if match is not None:
                    self.image_opts = f"{self.image_opts} {match.groups()[0]}"
                    continue

        logger.debug("Spec: %s", self.spec)
        logger.debug("Dockerfile: %s", self.dockerfile)
        logger.debug("Build Options: %s", self.build_opts)
        logger.debug("Run Options: %s", self.run_opts)
        logger.debug("Image Options: %s", self.image_opts)
        logger.debug("Engine: %s", self.engine)
        logger.debug("Custom Options: %s", self.custom_opts)
        logger.debug("Build mode: %s", self.mode)
        logger.debug("Shell: %s", self.shell)
        logger.debug("Allow shell: %s", self.allow_shell)

    def build(self) -> int:
        # Perform a build of the Dockerfile
        build_args = [self.engine, "build", "-f", self.expanded_dockerfile, "-q", self.spec]

        call_args: list[str] | str

        # Pass the paths to the engine unchanged, whether or not the shell is used.
        # Only BUILD_OPTS is expanded.
        if self.shell:
            call_args = f"{shlex.join(build_args)} {self.build_opts}"
        else:
            build_opts = [os.path.expandvars(x) for x in shlex.split(self.build_opts)]
            call_args = build_args + build_opts

        logger.debug("Build call args: %s", call_args)

        sys.stdout.flush()
        proc = subprocess.run(
            call_args,
            shell=self.shell,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self.env
        )
        # Bail out if the build failed, surfacing the engine's output
        if proc.returncode != 0:
            logger.error(proc.stdout.decode("utf-8", errors="replace"))
            return proc.returncode

        # The image id is the last line the engine printed on success
        output_lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
        check_val(len(output_lines) > 0, "Build succeeded, but produced no image id output")
        self.docker_image = output_lines[-1]
        logger.debug("Docker image SHA: %s", self.docker_image)

        return 0

    def run(self):
        logger.debug("Running container image")

        interactive_arg = ""
        if sys.stdin.isatty():
            logger.debug("Input is a TTY")
            interactive_arg = " -i "
        else:
            logger.debug("Input is not a TTY")

        run_cmd = f"{self.engine} run --rm {interactive_arg} -t {self.run_opts} {self.docker_image} {self.image_opts}"
        if self.shell:
            call_args = run_cmd

            # Quote each custom option so the shell passes it to the engine unchanged.
            # RUN_OPTS and IMAGE_OPTS are left for the shell to expand.
            for opt in self.custom_opts:
                call_args = f"{call_args} {shlex.quote(opt)}"
        else:
            call_args = shlex.split(run_cmd)
            call_args = [os.path.expandvars(x) for x in call_args]
            call_args = call_args + self.custom_opts

        logger.debug("Run call args: %s", call_args)

        sys.stdout.flush()
        return subprocess.run(call_args, shell=self.shell, env=self.env).returncode

def add_dockerfile_content(temp_file, dockerfile, limit=10):

    # Validate incoming arguments
    check_type(dockerfile, str, "Invalid dockerfile argument type")
    check_type(limit, int, "Invalid limit argumet type")

    check_val(limit >= 0, "Reached limit of include recursion")
    check_val(os.path.isfile(dockerfile), f"Referenced dockerfile does not exist: {dockerfile}")

    # Read all content from file
    lines = []
    with open(dockerfile, "r", encoding="utf-8") as file:
        lines = file.read().splitlines()

    dockerfile_dir = os.path.dirname(dockerfile)

    # Iterate through content, looking for includes
    for line in lines:

        # Check for an include match
        match = re.search(r"^\s*#\s*INCLUDE(?![A-Za-z0-9_])\s*(.*)", line)
        if match is not None:
            filename = match.groups()[0].strip()

            # Determine the full path to the include
            if not os.path.isabs(filename):
                filename = os.path.realpath(os.path.join(dockerfile_dir, filename))
            logger.debug("Including dockerfile: %s", filename)

            # Include this dockerfile at this point
            add_dockerfile_content(temp_file, filename, limit-1)

            continue

        # Add the line to the file
        temp_file.write(line + "\n")

def process_docker_spec(
    spec,
    /,
    dockerfile=None,
    debug=False,
    run=True,
    allow_shell=False,
    ignore_missing=False,
    mode=None,
    custom_opts=[],
) -> int:

    # Make sure we have a valid spec
    if spec is None or spec == "":
        raise InvalidSpecException("Spec must not be empty")

    if not os.path.exists(spec):
        raise InvalidSpecException(f"Spec does not exist: {spec}")

    # Make sure the mode is valid
    if mode is None:
        mode = "default"
    elif mode == "" or re.search(r"^[A-Za-z0-9]+$", mode) is None:
        raise ValueError("Invalid mode specified - Must be [A-Za-z0-9]+")

    # Work out what to do with the spec and optional dockerfile
    if dockerfile is not None and dockerfile != "":
        # We have a dockerfile reference, so the spec must be a directory
        if not os.path.isdir(spec):
            raise InvalidSpecException(
                "Dockerfile specified, but the spec is not a directory"
            )
    else:
        if os.path.isfile(spec):
            dockerfile = spec

            # A Dockerfile named without a directory is in the current directory
            spec = os.path.dirname(dockerfile) or "."
        elif os.path.isdir(spec):
            dockerfile = os.path.join(spec, "Dockerfile")
        else:
            raise InvalidSpecException(
                f"Could not determine type of target spec (directory or file): {spec}"
            )

    # At this point, spec is the path to the Docker build directory and dockerfile
    # is the location of the actual Dockerfile
    logger.debug("Directory: %s", spec)
    logger.debug("Dockerfile: %s", dockerfile)

    # Check if the dockerfile exists
    if not os.path.isfile(dockerfile):
        if ignore_missing:
            logger.warning("Dockerfile (%s) not found", dockerfile)
            return 0

        logger.error("Dockerfile (%s) not found", dockerfile)
        raise FileNotFoundError(dockerfile)

    # Create temporary file for docker file content
    with tempfile.NamedTemporaryFile("w+t") as temp_file:

        # Create a spec session to hold session info and do
        # a build and run
        options = SpecSession(
            spec=spec,
            dockerfile=dockerfile,
            custom_opts=custom_opts,
            allow_shell=allow_shell,
            mode=mode,
            expanded_dockerfile=temp_file.name
        )

        # Add dockerfile content to the temporary file
        # add_dockerfile_content will call itself to add any
        # referenced dockerfiles
        add_dockerfile_content(temp_file, dockerfile)

        # Parse options from dockerfile and update options
        temp_file.seek(0)
        lines = temp_file.read().splitlines()
        logger.debug("Accumulated dockerfile: \n%s", "\n".join(lines))
        options.parse_options(lines)

        # Build the dockerfile
        ret = options.build()
        if ret != 0:
            return ret

        # Optionally run the dockerfile
        if run:
            return options.run()

        return 0

def process_args():
    # Process the command line arguments
    parser = argparse.ArgumentParser(
        prog="dfbar", description="Dockerfile Build and Run", exit_on_error=False
    )

    # Mutually exclusive group to alter default behaviour
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument(
        "-p",
        action="store_true",
        dest="profile",
        help="A profile name to run. This is the name of a directory under ~/.dfbar to build and run",
    )

    group.add_argument(
        "-f",
        action="store",
        dest="dockerfile",
        help="Override the location of the Dockerfile. This is not valid is spec resolves to a directory",
    )

    group.add_argument(
        "-b",
        action="store_true",
        dest="basedir",
        help='The "spec" is a directory with subdirectories that should be built and run, in lexical order',
    )

    # Other options
    parser.add_argument(
        "-n",
        action="store_false",
        dest="run",
        help="Do not run the Dockerfile, only build",
    )

    parser.add_argument(
        "-i",
        action="store_true",
        dest="ignore_missing",
        help="Ignore missing Dockerfiles when running with a base directory",
    )

    parser.add_argument(
        "-v", "-d", action="store_true", dest="debug", help="Verbose/debug output"
    )

    parser.add_argument(
        "-s",
        action="store_true",
        dest="allow_shell",
        help=(
            "Allow use of the shell to execute the build, run and image options. "
            "This can be dangerous if the Dockerfile is from an untrusted source"
        ),
    )

    parser.add_argument(
        "-m",
        action="store",
        dest="mode",
        default=None,
        help=(
            "Mode to apply to the dockerfile build and run. Mode affects the "
            "configuration directives read from the Dockerfile"
        ),
    )

    parser.add_argument(
        "spec",
        action="store",
        help=(
            "The Dockerfile directory, Dockerfile, base directory or image profile, "
            "depending on options. Default to determine Dockerfile directory or Dockerfile"
        ),
    )

    parser.add_argument(
        "custom_opts",
        action="store",
        nargs=argparse.REMAINDER,
        help="Custom options to supply to the image being run",
    )

    args = parser.parse_args()

    # Store the options here to allow modification depending on options
    ignore_missing = args.ignore_missing
    dockerfile = args.dockerfile
    debug = args.debug
    run = args.run
    allow_shell = args.allow_shell
    mode = args.mode
    custom_opts = args.custom_opts

    # Logging configuration
    level = logging.INFO
    if debug:
        level = logging.DEBUG
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")
    logger = logging.getLogger(__name__)

    # Allow use of the shell for parsing by environment variable
    env_shell = os.environ.get("DFBAR_ALLOW_SHELL")
    if env_shell is not None and env_shell.lower() in ["1", "true"]:
        allow_shell = True

    spec_list = []

    # Make sure we have a valid spec
    if args.spec is None or args.spec == "":
        raise Exception("Spec must not be empty")

    # If we have a profile, set the directory to the location of the profile
    if args.profile:
        if ignore_missing:
            logger.warning("ignore missing does not apply with a profile name.")
            ignore_missing = False

        # Shell parsing is automatically allowed for profiles, unless disabled by environment var
        env_shell = os.environ.get("DFBAR_ALLOW_PROFILE_SHELL")
        if env_shell is not None and env_shell.lower() not in ["1", "true"]:
            allow_shell = False
        else:
            allow_shell = True

        # dockerfile should be empty and we have an array of a single directory/spec, representing the
        # profile to run
        spec_list = [os.path.join(os.path.expanduser("~"), ".dfbar", args.spec)]
    elif args.basedir:
        if dockerfile:
            logger.warning("Dockerfile is not valid with a base directory.")
            dockerfile = None

        # Collect a list of subdirectories and sort lexically
        spec_list = [x.path for x in os.scandir(args.spec) if x.is_dir()]
        spec_list.sort()
    else:
        # Not a base directory or profile

        if ignore_missing:
            logger.warning("ignore missing does not apply with a single directory.")
            ignore_missing = False

        spec_list = [args.spec]

    logger.debug("Processing specs:")
    logger.debug(json.dumps(spec_list, indent=2))
    logger.debug("")

    # Process the specs
    ret = 0
    try:
        for spec in spec_list:
            ret = process_docker_spec(
                spec,
                dockerfile=dockerfile,
                debug=debug,
                run=run,
                allow_shell=allow_shell,
                ignore_missing=ignore_missing,
                mode=mode,
                custom_opts=custom_opts,
            )

            if ret != 0:
                break
    except Exception as e:
        logger.error(f"Processing failed with error: {e}")
        return 1

    return ret


def main():
    try:
        ret = process_args()
        sys.stdout.flush()
        sys.exit(ret)
    except Exception as e:
        logging.getLogger(__name__).exception(e)
        sys.stdout.flush()
        sys.exit(1)


if __name__ == "__main__":
    main()
