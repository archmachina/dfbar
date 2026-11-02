import dfbar
import pytest


def make_session(mode="default", allow_shell=False):
    return dfbar.dfbar.SpecSession(
        spec="/tmp/spec",
        dockerfile="/tmp/spec/Dockerfile",
        custom_opts=[],
        allow_shell=allow_shell,
        mode=mode,
        expanded_dockerfile="/tmp/spec/Dockerfile.expanded",
    )


class TestParseOptionsArgValidation:
    def test_rejects_non_list_lines(self):
        session = make_session()
        with pytest.raises(TypeError):
            session.parse_options("not-a-list")

    def test_rejects_non_str_members(self):
        session = make_session()
        with pytest.raises(TypeError):
            session.parse_options([123])


class TestParseOptionsDirectives:
    def test_build_opts_accumulate_across_lines(self):
        session = make_session()
        session.parse_options(["# BUILD_OPTS --no-cache", "# BUILD_OPTS --pull"])
        assert session.build_opts == " --no-cache --pull"

    def test_run_opts_and_image_opts(self):
        session = make_session()
        session.parse_options(["# RUN_OPTS -v /host:/container", "# IMAGE_OPTS serve"])
        assert session.run_opts == " -v /host:/container"
        assert session.image_opts == " serve"

    def test_use_shell_enabled_when_allowed(self):
        session = make_session(allow_shell=True)
        session.parse_options(["# USE_SHELL"])
        assert session.shell is True

    def test_use_shell_raises_when_not_allowed(self):
        session = make_session(allow_shell=False)
        with pytest.raises(Exception, match="shell parsing not allowed"):
            session.parse_options(["# USE_SHELL"])

    def test_engine_override_valid(self):
        session = make_session()
        session.parse_options(["# ENGINE podman"])
        assert session.engine == "podman"

    def test_engine_override_invalid_raises(self):
        session = make_session()
        with pytest.raises(Exception, match="Unsupported engine"):
            session.parse_options(["# ENGINE invalid_engine"])

    def test_mode_specific_opts_apply_only_to_matching_mode(self):
        session = make_session(mode="test")
        session.parse_options(
            [
                "# test_BUILD_OPTS --extra",
                "# other_BUILD_OPTS --should-not-apply",
            ]
        )
        assert session.build_opts == " --extra"

    def test_mode_specific_opts_ignored_without_a_mode(self):
        session = make_session(mode=None)
        session.parse_options(["# test_BUILD_OPTS --extra"])
        assert session.build_opts == ""


class TestParseOptionsDirectiveFalsePositives:
    # Regression tests for a bug where a directive regex had no word
    # boundary, so an ordinary comment that merely started with a
    # directive's name (e.g. "# BUILD_OPTSOMETHING") was misread as that
    # directive.

    @pytest.mark.parametrize(
        "line",
        [
            "# BUILD_OPTSOMETHING weird comment",
            "# RUN_OPTSY not a directive",
            "# IMAGE_OPTSX also not a directive",
        ],
    )
    def test_opts_like_prefix_comment_is_not_misparsed(self, line):
        session = make_session()
        session.parse_options([line])
        assert session.build_opts == ""
        assert session.run_opts == ""
        assert session.image_opts == ""

    def test_use_shell_like_prefix_comment_is_not_misparsed(self):
        session = make_session(allow_shell=False)
        session.parse_options(["# USE_SHELLING is not a real directive"])
        assert session.shell is False

    def test_engine_like_prefix_comment_is_not_misparsed(self):
        session = make_session()
        session.parse_options(["# ENGINEER_NOTE: podman is nice"])
        assert session.engine == "docker"

    def test_mode_specific_prefix_comment_is_not_misparsed(self):
        session = make_session(mode="test")
        session.parse_options(["# test_BUILD_OPTSOMETHING unrelated"])
        assert session.build_opts == ""
