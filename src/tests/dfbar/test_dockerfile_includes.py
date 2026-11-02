import tempfile

import dfbar
import pytest


def write_file(path, content):
    path.write_text(content)
    return str(path)


def expand(dockerfile, limit=10):
    with tempfile.NamedTemporaryFile("w+t") as temp_file:
        dfbar.dfbar.add_dockerfile_content(temp_file, dockerfile, limit=limit)
        temp_file.seek(0)
        return temp_file.read()


class TestAddDockerfileContentArgValidation:
    def test_rejects_non_str_dockerfile(self):
        with tempfile.NamedTemporaryFile("w+t") as temp_file:
            with pytest.raises(TypeError):
                dfbar.dfbar.add_dockerfile_content(temp_file, 123)

    def test_rejects_non_int_limit(self):
        with tempfile.NamedTemporaryFile("w+t") as temp_file:
            with pytest.raises(TypeError):
                dfbar.dfbar.add_dockerfile_content(temp_file, "/tmp/x", limit="not-an-int")

    def test_rejects_missing_dockerfile(self, tmp_path):
        missing = str(tmp_path / "nope.Dockerfile")
        with tempfile.NamedTemporaryFile("w+t") as temp_file:
            with pytest.raises(ValueError, match="does not exist"):
                dfbar.dfbar.add_dockerfile_content(temp_file, missing)


class TestAddDockerfileContentIncludes:
    def test_plain_dockerfile_is_copied_verbatim(self, tmp_path):
        dockerfile = write_file(tmp_path / "Dockerfile", "FROM python:3.13\nRUN echo hi\n")
        assert expand(dockerfile) == "FROM python:3.13\nRUN echo hi\n"

    def test_include_with_absolute_path_is_expanded_inline(self, tmp_path):
        included = write_file(tmp_path / "common.Dockerfile", "RUN echo included\n")
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            f"FROM python:3.13\n# INCLUDE {included}\nRUN echo done\n",
        )
        assert expand(dockerfile) == "FROM python:3.13\nRUN echo included\nRUN echo done\n"

    def test_include_with_relative_path_resolves_against_dockerfile_dir(self, tmp_path):
        sub_dir = tmp_path / "sub"
        sub_dir.mkdir()
        write_file(sub_dir / "common.Dockerfile", "RUN echo included\n")
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            "FROM python:3.13\n# INCLUDE sub/common.Dockerfile\n",
        )
        assert expand(dockerfile) == "FROM python:3.13\nRUN echo included\n"

    def test_nested_includes_are_expanded_recursively(self, tmp_path):
        write_file(tmp_path / "grandchild.Dockerfile", "RUN echo grandchild\n")
        write_file(
            tmp_path / "child.Dockerfile",
            "RUN echo child\n# INCLUDE grandchild.Dockerfile\n",
        )
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            "FROM python:3.13\n# INCLUDE child.Dockerfile\n",
        )
        assert expand(dockerfile) == (
            "FROM python:3.13\nRUN echo child\nRUN echo grandchild\n"
        )

    def test_include_of_missing_file_raises(self, tmp_path):
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            f"# INCLUDE {tmp_path / 'missing.Dockerfile'}\n",
        )
        with pytest.raises(ValueError, match="does not exist"):
            expand(dockerfile)

    def test_self_include_raises_once_recursion_limit_is_reached(self, tmp_path):
        dockerfile = tmp_path / "Dockerfile"
        dockerfile.write_text(f"# INCLUDE {dockerfile}\n")
        with pytest.raises(ValueError, match="Reached limit of include recursion"):
            expand(str(dockerfile), limit=3)


class TestAddDockerfileContentIncludeFalsePositive:
    def test_include_like_prefix_comment_is_not_misparsed(self, tmp_path):
        # Regression test: "# INCLUDED ..." must not be treated as an
        # INCLUDE directive just because it starts with that keyword.
        dockerfile = write_file(
            tmp_path / "Dockerfile",
            "# INCLUDED in a prior step, see above\nFROM python:3.13\n",
        )
        assert expand(dockerfile) == "# INCLUDED in a prior step, see above\nFROM python:3.13\n"
