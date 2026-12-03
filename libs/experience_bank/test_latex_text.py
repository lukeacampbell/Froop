"""EB-023: one test per rule for to_text (EB-T04 criterion 9), plus EB-Q15's escaped braces."""
import pytest

from experience_bank.latex_text import is_blank, to_text


def test_rule_1_comments_are_removed():
    assert to_text("Shipped the beta % internal note\n two weeks early") == "Shipped the beta two weeks early"
    assert to_text(r"Grew revenue 20\% fast") == "Grew revenue 20% fast"  # an escaped % isn't a comment


def test_rule_1_structure_is_removed_with_environment_names():
    assert to_text(r"\begin{center}Alex Example\end{center}") == "Alex Example"
    assert to_text(r"\begin{itemize}[leftmargin=0.15in] \item First \item Second \end{itemize}") == "First Second"


def test_rule_2_links_keep_label_or_address():
    assert to_text(r"\href{https://example.com/x}{\underline{the guide}}") == "the guide"
    assert to_text(r"\url{https://example.com/docs}") == "https://example.com/docs"


@pytest.mark.parametrize("command", ["textbf", "textit", "emph", "underline", "texttt", "textsc", "small",
                                     "large", "mbox", "resumeItem"])
def test_rule_3_formatting_keeps_its_argument(command):
    assert to_text(f"Tuned \\{command}{{SQL}} queries") == "Tuned SQL queries"


def test_rule_3_declaration_without_argument_is_removed():
    assert to_text(r"\small 555-0100") == "555-0100"


@pytest.mark.parametrize("source", [r"a\vspace{-2pt}b", r"a \hspace*{1em} b", r"a\hfill b", r"a \\ b",
                                    r"a\\[4pt]b", r"\Huge \scshape a b", r"a\newline b", r"\centering a b"])
def test_rule_4_layout_is_removed_with_lengths(source):
    assert to_text(source) == "a b"


@pytest.mark.parametrize("source,expected", [(r"R\&D", "R&D"), (r"40\%", "40%"), (r"\$5K", "$5K"),
                                             (r"\#infra", "#infra"), (r"file\_name", "file_name"),
                                             (r"C:\textbackslash{}temp", "C:\\temp")])
def test_rule_5_escapes_become_their_character(source, expected):
    assert to_text(source) == expected


@pytest.mark.parametrize("source,expected", [("a~b", "a b"), ("3---5", "3\u20145"), ("2023--2024", "2023\u20132024"),
                                             ("``Kite''", '"Kite"'), ("Alex's `plan'", "Alex's `plan'")])
def test_rule_6_punctuation(source, expected):
    assert to_text(source) == expected


def test_rule_7_math_keeps_content_and_three_symbols():
    assert to_text(r"a $|$ b") == "a | b"
    assert to_text(r"$\sim$50 $\cdot$ x $\bullet$ y") == "~50 \u00b7 x \u2022 y"
    assert to_text(r"Ran $\alpha$ builds") == "Ran builds"


def test_rule_7_symbols_from_math_are_not_reprocessed():
    assert to_text(r"$\sim$") == "~"  # rule 6 turns a written ~ into a space, never one rule 7 produced


def test_rule_8_unknown_commands_keep_argument_text():
    assert to_text(r"Built in \lang{Rust}{2021} today") == "Built in Rust 2021 today"
    assert to_text(r"Built in \cpp{} and \cpp today") == "Built in and today"  # EB-022's known limitation


def test_rule_9_grouping_braces_and_whitespace():
    assert to_text("   Grouped {nested} text    with \n  extra spaces  ") == "Grouped nested text with extra spaces"


def test_eb_q15_escaped_braces_survive_rule_9():
    assert to_text(r"set \{x\}") == "set {x}"


def test_every_rule_only_deletes_markup():
    source = r"\textbf{Cut} costs~by 40\% for R\&D \href{https://example.com}{here}"
    assert to_text(source).split() == ["Cut", "costs", "by", "40%", "for", "R&D", "here"]


def test_is_blank():
    assert is_blank(r"\vspace{2pt} \\ % nothing") and not is_blank(r"\textbf{x}")
