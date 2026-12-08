"""EB-T12 criterion 4: the reader and strip_comments agree on an unclosed link address."""
from experience_bank import strip_comments
from reader import read_upload


def test_4_comment_after_an_unclosed_url_hides_begin_document():
    text = b"\\url{https://example.com\n% \\begin{document}\nHi\n"
    assert not read_upload(text).has_document_environment
    assert "begin{document}" not in strip_comments(text.decode("utf-8"))


def test_4_a_real_begin_document_after_the_comment_is_found():
    text = b"\\url{https://example.com\n% \\begin{document}\n\\begin{document}\nHi\n\\end{document}"
    upload = read_upload(text)
    assert upload.has_document_environment
    assert upload.body.startswith("\\begin{document}\nHi")
