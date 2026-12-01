import subprocess

import dfbar
import pytest


def make_session(custom_opts=None, mode="default"):
    return dfbar.dfbar.SpecSession(
        spec="/tmp/spec",
        dockerfile="/tmp/spec/Dockerfile",
        custom_opts=custom_opts if custom_opts is not None else [],
        allow_shell=False,
        mode=mode,
        expanded_dockerfile="/tmp/spec/Dockerfile.expanded",
    )


class TestBuild:
    def test_successful_build_sets_docker_image_from_last_output_line(self, monkeypatch):
        session = make_session()
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"Step 1/1\nsha256:abcdef123456\n"
        )
        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", lambda *a, **k: completed)

        assert session.build() == 0
        assert session.docker_image == "sha256:abcdef123456"

    def test_failed_build_returns_engine_exit_code(self, monkeypatch):
        session = make_session()
        completed = subprocess.CompletedProcess(args=[], returncode=1, stdout=b"build failed\n")
        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", lambda *a, **k: completed)

        assert session.build() == 1

    def test_build_without_shell_splits_the_command_into_args(self, monkeypatch):
        session = make_session()
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"sha256:xyz\n")

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        session.build()

        assert captured["kwargs"]["shell"] is False
        assert isinstance(captured["call_args"], list)
        assert captured["call_args"][0:2] == ["docker", "build"]

    def test_build_with_shell_passes_the_command_as_a_single_string(self, monkeypatch):
        session = make_session()
        session.shell = True
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"sha256:xyz\n")

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        session.build()

        assert captured["kwargs"]["shell"] is True
        assert isinstance(captured["call_args"], str)
        assert captured["call_args"].startswith("docker build")


class TestBuildRegressions:
    def test_non_ascii_build_output_does_not_raise(self, monkeypatch):
        # Regression test: build output was previously decoded with the
        # "ascii" codec, so any non-ASCII byte raised UnicodeDecodeError
        # instead of surfacing the real engine error.
        session = make_session()
        stdout = "café build error\n".encode("utf-8")
        completed = subprocess.CompletedProcess(args=[], returncode=1, stdout=stdout)
        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", lambda *a, **k: completed)

        assert session.build() == 1

    def test_empty_stdout_on_success_raises_a_clear_error(self, monkeypatch):
        # Regression test: a build that exits 0 with empty stdout used to
        # raise an unhandled IndexError from splitlines()[-1].
        session = make_session()
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=b"")
        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", lambda *a, **k: completed)

        with pytest.raises(ValueError, match="no image id output"):
            session.build()

    @pytest.mark.parametrize(
        "name",
        [
            "my project",
            "$HOME",
            "$(echo injected)",
            "`echo injected`",
            "it's",
            'say "hi"',
            "back\\slash",
            "a; echo injected",
            "*",
        ],
    )
    @pytest.mark.parametrize("shell", [True, False])
    def test_build_paths_reach_the_engine_unchanged(self, tmp_path, monkeypatch, shell, name):
        # Regression test: the spec and expanded Dockerfile paths were added to
        # the build command unquoted, so spaces split them, variables in them
        # were expanded and, with USE_SHELL, the host shell ran any commands.
        monkeypatch.setenv("DFBAR_TEST_VALUE", "expanded")
        args_file = tmp_path / "args"
        engine = tmp_path / "engine"
        engine.write_text(
            f"#!/bin/sh\nprintf '%s\\0' \"$@\" > '{args_file}'\necho sha256:xyz\n"
        )
        engine.chmod(0o755)

        session = make_session()
        session.engine = str(engine)
        session.shell = shell
        session.spec = f"/tmp/{name}"
        session.expanded_dockerfile = f"/tmp/{name}/expanded"
        session.build_opts = ' --build-arg "VALUE=$DFBAR_TEST_VALUE"'

        assert session.build() == 0

        # Each argument ends with a NUL, so drop the empty item after the last one.
        # Variables in BUILD_OPTS must still be expanded.
        received = args_file.read_text().split("\0")[:-1]
        assert received == [
            "build",
            "-f",
            f"/tmp/{name}/expanded",
            "-q",
            f"/tmp/{name}",
            "--build-arg",
            "VALUE=expanded",
        ]


class TestRun:
    def test_run_without_shell_appends_custom_opts_as_separate_args(self, monkeypatch):
        session = make_session(custom_opts=["--flag", "value"])
        session.docker_image = "sha256:xyz"
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: False)
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)

        assert session.run() == 0
        assert captured["call_args"][-2:] == ["--flag", "value"]

    def test_run_with_shell_quotes_each_custom_opt(self, monkeypatch):
        session = make_session(custom_opts=['He said "hi"'])
        session.shell = True
        session.docker_image = "sha256:xyz"
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: False)
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        session.run()

        assert isinstance(captured["call_args"], str)
        assert captured["call_args"].endswith("'He said \"hi\"'")

    def test_run_adds_interactive_flag_when_stdin_is_a_tty(self, monkeypatch):
        session = make_session()
        session.docker_image = "sha256:xyz"
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: True)
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        session.run()

        assert "-i" in captured["call_args"]

    def test_run_omits_interactive_flag_when_stdin_is_not_a_tty(self, monkeypatch):
        session = make_session()
        session.docker_image = "sha256:xyz"
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: False)
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["call_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        session.run()

        assert "-i" not in captured["call_args"]


class TestRunRegressions:
    @pytest.mark.parametrize(
        "opt",
        [
            "costs $5 and $HOME",
            "$(echo injected)",
            "`echo injected`",
            'He said "hi"',
            "it's two words",
            "back\\slash",
            "trailing backslash\\",
            '\\" ; echo injected ; \\"',
            "a; b && c | d > e",
            "*",
            "line one\nline two",
            "",
        ],
    )
    @pytest.mark.parametrize("shell", [True, False])
    def test_custom_opts_reach_the_engine_unchanged(self, tmp_path, monkeypatch, shell, opt):
        # Regression test: with USE_SHELL, custom options were wrapped in
        # double quotes with only " escaped, so the host shell still expanded
        # variables, ran command substitutions and processed backslashes.
        args_file = tmp_path / "args"
        engine = tmp_path / "engine"
        engine.write_text(f"#!/bin/sh\nprintf '%s\\0' \"$@\" > '{args_file}'\n")
        engine.chmod(0o755)

        session = make_session(custom_opts=["first", opt, "last"])
        session.engine = str(engine)
        session.shell = shell
        session.docker_image = "sha256:xyz"
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: False)

        assert session.run() == 0

        # Each argument ends with a NUL, so drop the empty item after the last one
        received = args_file.read_text().split("\0")[:-1]
        assert received[received.index("sha256:xyz") + 1:] == ["first", opt, "last"]
