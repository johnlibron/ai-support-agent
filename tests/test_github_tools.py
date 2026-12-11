import json

import pytest

from support_agent.github import RepoRef
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub, FakeMirror


@pytest.fixture
def box():
    return Toolbox(FakeGitHub().repo())


def call(box, name, **kwargs):
    return json.loads(box.call(name, kwargs))


@pytest.mark.parametrize("value", ["acme/shop", "https://github.com/acme/shop", "https://github.com/acme/shop.git/"])
def test_repo_ref_parses_common_forms(value):
    assert str(RepoRef.parse(value)) == "acme/shop"


def test_repo_ref_rejects_junk():
    with pytest.raises(ValueError):
        RepoRef.parse("just-a-name")


def test_read_file_numbers_lines_and_links_to_github(box):
    result = call(box, "read_file", path="app/checkout.py", start_line=2)
    assert result["content"].splitlines()[0] == "    2      discount = cart.discount"
    assert result["url"] == "https://github.com/acme/shop/blob/main/app/checkout.py#L2"
    assert result["total_lines"] == 3


def test_missing_file_is_an_error_the_model_can_read(box):
    assert "404" in call(box, "read_file", path="nope.py")["error"]


def test_search_code_greps_the_mirror_with_links(box):
    first = call(box, "search_code", query="discount\\.amount")[0]
    assert first == {
        "path": "app/checkout.py",
        "line": 3,
        "text": "return cart.subtotal - discount.amount",
        "url": "https://github.com/acme/shop/blob/main/app/checkout.py#L3",
    }


def test_search_code_falls_back_to_the_api_without_git():
    box = Toolbox(FakeGitHub().repo(mirror=FakeMirror(broken=True)))
    assert call(box, "search_code", query="discount")[0]["path"] == "app/checkout.py"


def test_recent_commits_keep_the_first_line(box):
    assert call(box, "recent_commits")[0] == {
        "sha": "abc1234567",
        "date": "2026-01-02",
        "author": "Dev",
        "message": "Add discounts",
    }


def test_search_issues(box):
    assert call(box, "search_issues", query="checkout 500")[0]["number"] == 7


def test_list_dir(box):
    assert {e["path"] for e in call(box, "list_dir")} == {"README.md", "app"}


def test_unknown_tool_and_missing_args(box):
    assert "unknown tool" in call(box, "drop_database")["error"]
    assert "missing path" in call(box, "read_file")["error"]
    assert "not valid JSON" in json.loads(box.call("read_file", "{oops"))["error"]


def test_specs_are_openai_style_functions(box):
    names = [s["function"]["name"] for s in box.specs()]
    assert "search_code" in names and all(s["type"] == "function" for s in box.specs())
