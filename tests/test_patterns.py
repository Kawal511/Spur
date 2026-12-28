import pytest

from data_tools.patterns import parse_patterns

ROW = "2022/09/01 10:00,010,A2,0020,A1,100.00,Euro,100.00,Euro,ACH,1"


def test_reads_schemes_with_and_without_detail() -> None:
    schemes = parse_patterns(
        [
            "BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 16-degree Fan-Out", ROW,
            "END LAUNDERING ATTEMPT - FAN-OUT", "",
            "BEGIN LAUNDERING ATTEMPT - STACK", ROW, ROW, "END LAUNDERING ATTEMPT - STACK",
        ]
    )  # fmt: skip
    assert [(s.scheme_id, s.pattern, s.detail, len(s.rows)) for s in schemes] == [
        (1, "FAN-OUT", "Max 16-degree Fan-Out", 1),
        (2, "STACK", "", 2),
    ]


@pytest.mark.parametrize(
    "lines",
    [
        [ROW],
        ["BEGIN LAUNDERING ATTEMPT - STACK", ROW],
        ["BEGIN LAUNDERING ATTEMPT - STACK", ROW, "END LAUNDERING ATTEMPT - CYCLE"],
        ["BEGIN LAUNDERING ATTEMPT - STACK", "too,short", "END LAUNDERING ATTEMPT - STACK"],
    ],
)
def test_rejects_broken_files(lines: list[str]) -> None:
    with pytest.raises(ValueError):
        parse_patterns(lines)
