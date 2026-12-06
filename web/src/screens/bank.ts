// The experience bank as `get_bank` returns it (EB-I03). The API passes it through unchanged and
// its OpenAPI schema types it only as an object, so the shape is written here, from
// libs/experience_bank/contracts/get_bank.example.json. Resume.test.tsx renders that file, so a
// change to the contract shows up as a failing test.

/** A piece of the student's resume: the LaTeX as written, and the plain text Froop shows. */
export interface Text {
  source: string;
  text: string;
}

export interface Bullet extends Text {
  itemId: string;
}

export interface Entry {
  itemId: string;
  entryType: string;
  /** Named by their place in Jake's layout: topLeft, topRight, bottomLeft, bottomRight, or left, right. */
  fields: Record<string, Text>;
  bullets: Bullet[];
  subEntries: Entry[];
}

export interface SkillCategory {
  itemId: string;
  name: Text;
  skills: Bullet[];
}

export interface Section {
  itemId: string;
  category: string;
  heading: Text;
  entries: Entry[];
  bullets: Bullet[];
  skillCategories: SkillCategory[];
}

export interface UnclassifiedSection extends Text {
  itemId: string;
  heading: Text;
}

export interface Bank {
  docId: string | null;
  status: string;
  header: (Text & { itemId: string }) | null;
  sections: Record<string, Section[]>;
  unclassified: UnclassifiedSection[];
}

/** The order the fields of an entry are read in, left to right and top to bottom. */
export const FIELD_ORDER = ["topLeft", "topRight", "bottomLeft", "bottomRight", "left", "right"];
