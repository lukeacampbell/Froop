"""EB-T09 criterion 3, the parser's half: `source` doesn't change, only `text`.

The new EB-T08 sample `link_percent` has a raw % in link addresses in its header.
Its expected output is also checked by test_structure.py (every sample) and its
bank fixture by test_bank_fixtures.py.
"""
from experience_bank import sample_files
from reader import read_upload
from structure import parse_resume


def test_3_header_source_is_the_upload_as_written():
    upload = read_upload(sample_files.read("link_percent"))
    header = parse_resume(upload).header
    assert upload.text[header.start:header.start + len(header.source)] == header.source
    # The comments and raw addresses are still in `source`, exactly as the student wrote them.
    for written in ("\\href{https://example.com/alex%20example}", "\\url{https://example.com/cv%20v2}",
                    "% raw percent-encoding in a link address is not a comment",
                    "% \\href{https://example.com/old%20site}{Old site}", "{Talks % hidden note"):
        assert written in header.source, written


def test_3_header_text_keeps_the_address_and_drops_comments():
    header = parse_resume(read_upload(sample_files.read("link_percent"))).header
    assert header.text == sample_files.expected("link_percent")["header"]["text"]
    assert header.text == "Alex Example 555-0100 | Portfolio | https://example.com/cv%20v2 | Talks and demos"
