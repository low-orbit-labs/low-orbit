import pytest

import harness.reads


# Commands that only read are cleared; any that could do more aren't.
@pytest.mark.parametrize(
    ("command", "cleared"),
    [
        ("ls -la", True),
        ("cd src && git status && git --no-pager diff --stat", True),
        ("grep -rn 'a|b' source *.py | head -20", True),
        ("sed -n 1,20p notes.txt 2>/dev/null", True),
        ("find . -name '*.py' -type f 2>&1", True),
        ("sort names.txt | uniq -c", True),
        ("jq '{a, b}' data.json", True),
        ("rm -rf build", False),
        ("ls > files.txt", False),
        ("cat $(which rm)", False),
        ("cat `which rm`", False),
        ("ls & rm x", False),
        ("ls\nrm x", False),
        ("ls #x; rm -rf y", False),
        ("ls *(e:'rm x':)", False),
        ("FOO=1 ls", False),
        ("/bin/rm x", False),
        ("find . -delete", False),
        ("find . -name x {-delete,}", False),
        ("find . *", False),
        ("find . $where", False),
        ('find . "$where"', False),
        ("find . -exec rm {} +", False),
        ("sort -uo out names.txt", False),
        ("sort --out=out names.txt", False),
        ("sed -i 1d notes.txt", False),
        ("sed -n 1p *", False),
        ("uniq names.txt out.txt", False),
        ("git push", False),
        ("git -c core.pager=sh log", False),
        ("git log --output=x", False),
        ("git diff -- *", False),
        ("rg --pre ./x foo", False),
        ("cat < notes.txt <> out", False),
    ],
)
def test_only_commands_that_read_are_cleared(command, cleared):
    assert harness.reads.is_cleared(command) == cleared


def test_what_isnt_a_command_isnt_cleared():
    assert not harness.reads.is_cleared(None) and not harness.reads.is_cleared("")
