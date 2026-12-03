"""Test helpers for every area that reads the bank (root AGENTS.md: unit-testable, independent work).

`seed_bank` writes a parsed bank in the package's own storage format, so the
API, Matcher, and Renderer tests can use the real package against moto
without running the parser. The sample person is made up (EB-T08 criterion 1).
"""
import time
from datetime import datetime, timezone

from . import store


def _st(source, text):
    return {"source": source, "text": text}


def sample_items(doc_id):
    """A small Jake's Resume bank: header, education, experience (with a sub-role), projects, skills, one leftover.

    Entry fields are named by their place in Jake's layout, as the parser stores them (EB-T08):
    topLeft, topRight, bottomLeft, bottomRight for resumeSubheading, and left, right for
    resumeSubSubheading and resumeProjectHeading. The same argument means different things in
    different sections: a school comes first in education, a role first in experience.
    """
    i = lambda n: store.item_id(doc_id, n)  # noqa: E731
    return [
        {"itemType": "HeaderBlock", "itemId": i(1), "position": 0,
         **_st(r"\textbf{\Huge \scshape Alex Example} \\ alex@example.com", "Alex Example alex@example.com")},
        {"itemType": "Section", "itemId": i(2), "category": "education", "position": 1,
         "heading": _st("Education", "Education")},
        {"itemType": "Entry", "itemId": i(3), "sectionId": i(2), "entryType": "education", "position": 0,
         "fields": {"topLeft": _st("Example State University", "Example State University"),
                    "topRight": _st("Springfield, ST", "Springfield, ST"),
                    "bottomLeft": _st("Bachelor of Science in Computer Science",
                                      "Bachelor of Science in Computer Science"),
                    "bottomRight": _st("Aug. 2023 -- May 2027", "Aug. 2023 – May 2027")}},
        {"itemType": "Section", "itemId": i(4), "category": "experience", "position": 2,
         "heading": _st("Experience", "Experience")},
        {"itemType": "Entry", "itemId": i(5), "sectionId": i(4), "entryType": "role", "position": 0,
         "fields": {"topLeft": _st("Software Intern", "Software Intern"),
                    "topRight": _st("May 2025 -- Aug. 2025", "May 2025 – Aug. 2025"),
                    "bottomLeft": _st("Sample Labs", "Sample Labs"),
                    "bottomRight": _st("Remote", "Remote")}},
        {"itemType": "Bullet", "itemId": i(6), "sectionId": i(4), "entryId": i(5), "position": 0,
         **_st(r"Cut report time by 40\% with \textbf{Python}", "Cut report time by 40% with Python")},
        {"itemType": "Bullet", "itemId": i(7), "sectionId": i(4), "entryId": i(5), "position": 1,
         **_st(r"Wrote tests for R\&D tools", "Wrote tests for R&D tools")},
        {"itemType": "Entry", "itemId": i(8), "sectionId": i(4), "entryType": "subrole", "parentEntryId": i(5),
         "position": 1, "fields": {"left": _st("Lead Intern", "Lead Intern"),
                                   "right": _st("Aug. 2025", "Aug. 2025")}},
        {"itemType": "Bullet", "itemId": i(9), "sectionId": i(4), "entryId": i(8), "position": 0,
         **_st("Mentored two new interns", "Mentored two new interns")},
        {"itemType": "Section", "itemId": i(10), "category": "projects", "position": 3,
         "heading": _st("Projects", "Projects")},
        {"itemType": "Entry", "itemId": i(11), "sectionId": i(10), "entryType": "project", "position": 0,
         "fields": {"left": _st(r"\textbf{Gradebook} $|$ \emph{Flask}", "Gradebook | Flask"),
                    "right": _st("2024", "2024")}},
        {"itemType": "Bullet", "itemId": i(12), "sectionId": i(10), "entryId": i(11), "position": 0,
         **_st("Built a grade tracker used by 30 students", "Built a grade tracker used by 30 students")},
        {"itemType": "Section", "itemId": i(13), "category": "technical_skills", "position": 4,
         "heading": _st("Technical Skills", "Technical Skills")},
        {"itemType": "SkillCategory", "itemId": i(14), "sectionId": i(13), "position": 0,
         "name": _st("Languages", "Languages")},
        {"itemType": "Skill", "itemId": i(15), "sectionId": i(13), "skillCategoryId": i(14), "position": 0,
         **_st("Python", "Python")},
        {"itemType": "Skill", "itemId": i(16), "sectionId": i(13), "skillCategoryId": i(14), "position": 1,
         **_st("C/C++", "C/C++")},
        {"itemType": "UnclassifiedSection", "itemId": i(17), "position": 5,
         "heading": _st("Hackathons", "Hackathons"), **_st("Placed 2nd at Example Hacks", "Placed 2nd at Example Hacks")},
    ]


def seed_upload(table, sub, doc_id, status, *, uploaded_at=None, upload_expires_at=None, pending_since=None,
                reason=None, regenerate=False):
    """Write one upload record, as create_upload (EB-T02) and the parser (EB-T05) will."""
    now = time.time()
    record = {**store.upload_key(sub, doc_id), "itemType": "Upload", "docId": doc_id, "status": status,
              "uploadedAt": uploaded_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
              "uploadExpiresAt": int(upload_expires_at if upload_expires_at is not None else now + 900),
              "regenerate": regenerate}
    if pending_since is not None:
        record["pendingSince"] = int(pending_since)
    if reason:
        record["reason"] = reason
    store.put(table, record)
    return record


def seed_bank(table, sub, doc_id="doc1", *, items=None, current=True, status="parsed", uploaded_at=None):
    """Write a parsed upload, its items (default: sample_items), and optionally the current pointer."""
    record = seed_upload(table, sub, doc_id, status, uploaded_at=uploaded_at)
    for item in items if items is not None else sample_items(doc_id):
        store.put(table, {**store.item_key(sub, item["itemId"]), "docId": doc_id, **item})
    if current:
        store.put(table, {**store.current_key(sub), "itemType": "CurrentUpload", "docId": doc_id,
                          "uploadedAt": record["uploadedAt"]})
    return doc_id
