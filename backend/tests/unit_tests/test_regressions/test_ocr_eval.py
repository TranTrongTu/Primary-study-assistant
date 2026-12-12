"""The scoring of scripts/ocr_eval.py, without calling a model."""

from scripts.ocr_eval import edit_distance, score, without_marks


def test_edit_distance_counts_substitutions_insertions_and_deletions():
    assert edit_distance("con mèo", "con mèo") == 0
    assert edit_distance("con mèo", "con meo") == 1
    assert edit_distance("abc", "abxc") == 1
    assert edit_distance("abc", "ac") == 1
    assert edit_distance("", "ab") == 2


def test_latex_asked_for_by_the_prompt_is_not_an_error():
    assert score("Ví dụ 6 × 8 = 48.", "Ví dụ $6 \\times 8 = 48$.")["errors"] == 0


def test_bold_and_line_breaks_are_not_errors():
    assert score("Bài 1\nCon mèo", "**Bài 1**  Con mèo")["errors"] == 0


def test_a_wrong_tone_mark_counts_only_with_marks():
    result = score("Đọc bài thơ", "Đoc bài thơ")

    assert result["errors"] == 1
    assert result["errors_ignoring_marks"] == 0
    assert without_marks("Đường") == "Duong"
