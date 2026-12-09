import pytest

from backend.agents.handbook_rag.access import ROLES, UnknownRole, group_for_path, groups_for_role


@pytest.mark.parametrize(
    "role,groups",
    [
        ("employee", {"general"}),
        ("engineer", {"general", "engineering"}),
        ("people_manager", {"general", "people"}),
        ("finance_legal", {"general", "finance-legal"}),
        ("security", {"general", "engineering", "security"}),
    ],
)
def test_role_groups(role, groups):
    assert set(groups_for_role(role)) == groups


def test_there_are_only_five_roles():
    assert len(ROLES) == 5


@pytest.mark.parametrize("role", ["admin", "", "Engineer", None])
def test_unknown_role_raises(role):
    with pytest.raises(UnknownRole):
        groups_for_role(role)


@pytest.mark.parametrize(
    "path,group",
    [
        ("handbook/engineering/infrastructure/_index.md", "engineering"),
        ("handbook/security/_index.md", "security"),
        ("handbook/finance/a.md", "finance-legal"),
        ("handbook/legal/a.md", "finance-legal"),
        ("handbook/people-group/a.md", "people"),
        ("handbook/total-rewards/a.md", "people"),
        ("handbook/hiring/a.md", "people"),
        ("handbook/people-policies/a.md", "general"),
        ("handbook/_index.md", "general"),
        ("job-description-library/sales/a.md", "general"),
    ],
)
def test_path_group(path, group):
    assert group_for_path(path) == group


@pytest.mark.parametrize(
    "path", ["handbook/new-folder/a.md", "other/a.md", "handbook/engineering-x/a.md"]
)
def test_unassigned_path_has_no_group(path):
    assert group_for_path(path) is None


def test_changing_returned_groups_does_not_widen_the_role():
    groups = groups_for_role("employee")
    try:
        groups.append("security")
    except AttributeError:
        pass  # inmutable: también vale
    assert set(groups_for_role("employee")) == {"general"}
