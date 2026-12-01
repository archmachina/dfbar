import os
import subprocess

import dfbar
import pytest


class TestProcessDockerSpecValidation:
    def test_raises_on_empty_spec(self):
        with pytest.raises(dfbar.dfbar.InvalidSpecException, match="must not be empty"):
            dfbar.dfbar.process_docker_spec("")

    def test_raises_on_none_spec(self):
        with pytest.raises(dfbar.dfbar.InvalidSpecException, match="must not be empty"):
            dfbar.dfbar.process_docker_spec(None)

    def test_raises_when_spec_path_does_not_exist(self, tmp_path):
        missing = str(tmp_path / "does-not-exist")
        with pytest.raises(dfbar.dfbar.InvalidSpecException, match="does not exist"):
            dfbar.dfbar.process_docker_spec(missing)

    def test_raises_on_invalid_mode(self, tmp_path):
        spec_dir = tmp_path / "spec"
        spec_dir.mkdir()
        with pytest.raises(ValueError, match="Invalid mode"):
            dfbar.dfbar.process_docker_spec(str(spec_dir), mode="not valid!")

    def test_raises_when_dockerfile_given_but_spec_is_not_a_directory(self, tmp_path):
        spec_file = tmp_path / "spec_file"
        spec_file.write_text("FROM scratch\n")
        dockerfile = tmp_path / "Dockerfile"
        dockerfile.write_text("FROM scratch\n")

        with pytest.raises(dfbar.dfbar.InvalidSpecException, match="not a directory"):
            dfbar.dfbar.process_docker_spec(str(spec_file), dockerfile=str(dockerfile))

    def test_raises_for_a_spec_that_is_neither_a_file_nor_a_directory(self, tmp_path):
        fifo_path = tmp_path / "myfifo"
        os.mkfifo(fifo_path)

        with pytest.raises(dfbar.dfbar.InvalidSpecException, match="Could not determine type"):
            dfbar.dfbar.process_docker_spec(str(fifo_path))

    def test_missing_dockerfile_returns_zero_when_ignored(self, tmp_path):
        spec_dir = tmp_path / "spec"
        spec_dir.mkdir()

        assert dfbar.dfbar.process_docker_spec(str(spec_dir), ignore_missing=True) == 0

    def test_missing_dockerfile_raises_when_not_ignored(self, tmp_path):
        spec_dir = tmp_path / "spec"
        spec_dir.mkdir()

        with pytest.raises(FileNotFoundError):
            dfbar.dfbar.process_docker_spec(str(spec_dir))


class TestProcessDockerSpecEndToEnd:
    def test_wires_includes_and_options_through_to_build_and_run(self, tmp_path, monkeypatch):
        write_file(tmp_path / "common.Dockerfile", "RUN echo included\n")
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            "FROM python:3.13\n"
            f"# INCLUDE {tmp_path / 'common.Dockerfile'}\n"
            "# BUILD_OPTS --no-cache\n"
            "# RUN_OPTS -e FOO=bar\n",
        )

        captured = {}

        def fake_run(call_args, **kwargs):
            if call_args[1] == "build":
                captured["build_args"] = call_args
                return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"sha256:abc123\n")

            captured["run_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)
        monkeypatch.setattr(dfbar.dfbar.sys.stdin, "isatty", lambda: False)

        ret = dfbar.dfbar.process_docker_spec(str(tmp_path), custom_opts=["extra-arg"])

        assert ret == 0
        assert dockerfile  # the Dockerfile written above is what was built
        assert "--no-cache" in captured["build_args"]
        assert "-e" in captured["run_args"] and "FOO=bar" in captured["run_args"]
        assert "sha256:abc123" in captured["run_args"]
        assert "extra-arg" in captured["run_args"]

    def test_dockerfile_in_current_directory_builds_from_that_directory(self, tmp_path, monkeypatch):
        # Regression test: a Dockerfile named without a directory left the spec
        # empty, so the build command had no build directory.
        write_file(tmp_path / "Dockerfile", "FROM python:3.13\n")
        monkeypatch.chdir(tmp_path)
        captured = {}

        def fake_run(call_args, **kwargs):
            captured["build_args"] = call_args
            return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"sha256:abc123\n")

        monkeypatch.setattr(dfbar.dfbar.subprocess, "run", fake_run)

        assert dfbar.dfbar.process_docker_spec("Dockerfile", run=False) == 0
        assert captured["build_args"][-2:] == ["-q", "."]


def write_file(path, content):
    path.write_text(content)
    return str(path)
