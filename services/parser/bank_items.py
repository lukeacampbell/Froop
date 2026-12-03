"""EB-T05: turn a ParsedResume into the bank items the experience-bank package stores.

Item IDs are `{docId}.{n}` (EB-T01). Every item keeps `source` (an exact slice of
the upload) and `text` (EB-012, EB-023). Leftover sections become
UnclassifiedSection items until EB-T06 classifies them.
"""
from experience_bank import store


def to_bank_items(resume, doc_id):
    """A list of item dicts in experience_bank's storage shape (without table keys)."""
    items, counter = [], iter(range(1, 1_000_000))

    def new_id():
        return store.item_id(doc_id, next(counter))

    def st(span):
        return {"source": span.source, "text": span.text}

    if resume.header:
        items.append({"itemType": "HeaderBlock", "itemId": new_id(), "position": 0, **st(resume.header)})

    blocks = [("section", s.heading.start, s) for s in resume.sections]
    blocks += [("leftover", left.heading.start, left) for left in resume.leftovers]
    for position, (kind, _, block) in enumerate(sorted(blocks, key=lambda b: b[1]), start=1):
        if kind == "leftover":
            items.append({"itemType": "UnclassifiedSection", "itemId": new_id(), "position": position,
                          "heading": st(block.heading), "reason": block.reason, **st(block.source)})
            continue
        section_id = new_id()
        items.append({"itemType": "Section", "itemId": section_id, "category": block.category,
                      "position": position, "heading": st(block.heading)})

        def add_entry(entry, index, parent_id=None):
            entry_id = new_id()
            item = {"itemType": "Entry", "itemId": entry_id, "sectionId": section_id, "entryType": entry.entry_type,
                    "position": index, "fields": {name: st(span) for name, span in entry.fields.items()}}
            if parent_id:
                item["parentEntryId"] = parent_id
            items.append(item)
            for b, bullet in enumerate(entry.bullets):
                items.append({"itemType": "Bullet", "itemId": new_id(), "sectionId": section_id,
                              "entryId": entry_id, "position": b, **st(bullet)})
            for s, sub in enumerate(entry.sub_entries, start=len(entry.bullets)):
                add_entry(sub, s, entry_id)

        for e, entry in enumerate(block.entries):
            add_entry(entry, e)
        for b, bullet in enumerate(block.bullets):
            items.append({"itemType": "Bullet", "itemId": new_id(), "sectionId": section_id,
                          "position": b, **st(bullet)})
        for c, (name, skills) in enumerate(block.skill_categories):
            category_id = new_id()
            items.append({"itemType": "SkillCategory", "itemId": category_id, "sectionId": section_id,
                          "position": c, "name": st(name)})
            for k, skill in enumerate(skills):
                items.append({"itemType": "Skill", "itemId": new_id(), "sectionId": section_id,
                              "skillCategoryId": category_id, "position": k, **st(skill)})
    return items
