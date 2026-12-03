"""DEL-T01: the Froop resume template (DEL-001) and the document builder.

One template, owned by delivery, defines the layout and every macro that
experience_bank.supported_templates() lists, so any item `source` from a
supported template renders (EB-015). The student's own preamble is never used.
The layout is Jake's Resume (MIT license, credited below).

Sources passed to build_document must already be sanitized (DEL-T02).
"""

PACKAGES = ["latexsym", "fullpage", "titlesec", "marvosym", "color", "verbatim", "enumitem", "hyperref",
            "fancyhdr", "babel", "tabularx"]  # DEL-T01 criterion 3, plus glyphtounicode.tex

PREAMBLE = r"""%-------------------------
% Froop resume template (DEL-001), based on Jake's Resume
% Jake's Resume: Author Jake Gutierrez, based off of https://github.com/sb2nov/resume, MIT License
%-------------------------
\documentclass[letterpaper,11pt]{article}

\usepackage{latexsym}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage{marvosym}
\usepackage[usenames,dvipsnames]{color}
\usepackage{verbatim}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}
\input{glyphtounicode}

\pagestyle{fancy}
\fancyhf{}
\fancyfoot{}
\renewcommand{\headrulewidth}{0pt}
\renewcommand{\footrulewidth}{0pt}

\addtolength{\oddsidemargin}{-0.5in}
\addtolength{\evensidemargin}{-0.5in}
\addtolength{\textwidth}{1in}
\addtolength{\topmargin}{-.5in}
\addtolength{\textheight}{1.0in}

\urlstyle{same}
\raggedbottom
\raggedright
\setlength{\tabcolsep}{0in}

\titleformat{\section}{
  \vspace{-4pt}\scshape\raggedright\large
}{}{0em}{}[\color{black}\titlerule \vspace{-5pt}]

\pdfgentounicode=1
% DEL-T02 criterion 4: keep PDF objects uncompressed, so the page count can be read from the PDF.
\pdfobjcompresslevel=0

\newcommand{\resumeItem}[1]{
  \item\small{
    {#1 \vspace{-2pt}}
  }
}

\newcommand{\resumeSubheading}[4]{
  \vspace{-2pt}\item
    \begin{tabular*}{0.97\textwidth}[t]{l@{\extracolsep{\fill}}r}
      \textbf{#1} & #2 \\
      \textit{\small#3} & \textit{\small #4} \\
    \end{tabular*}\vspace{-7pt}
}

\newcommand{\resumeSubSubheading}[2]{
    \item
    \begin{tabular*}{0.97\textwidth}{l@{\extracolsep{\fill}}r}
      \textit{\small#1} & \textit{\small #2} \\
    \end{tabular*}\vspace{-7pt}
}

\newcommand{\resumeProjectHeading}[2]{
    \item
    \begin{tabular*}{0.97\textwidth}{l@{\extracolsep{\fill}}r}
      \small#1 & #2 \\
    \end{tabular*}\vspace{-7pt}
}

\newcommand{\resumeSubItem}[1]{\resumeItem{#1}\vspace{-4pt}}

\renewcommand\labelitemii{$\vcenter{\hbox{\tiny$\bullet$}}$}

\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItemListEnd}{\end{itemize}\vspace{-5pt}}
"""

# DEL-T01 criterion 2 and DEL-015: the order sections appear in. Leadership and any
# category not listed are never included.
SECTION_ORDER = ["education", "experience", "projects", "technical_skills", "awards", "certifications",
                 "publications"]
DEFAULT_HEADINGS = {"education": "Education", "experience": "Experience", "projects": "Projects",
                    "technical_skills": "Technical Skills", "awards": "Awards", "certifications": "Certifications",
                    "publications": "Publications"}


def build_document(resume):
    """The full .tex for a selected resume.

    `resume` follows experience_bank's get_bank shape, already trimmed to what
    fits (DEL-T03): {"header": {"source"} or None, "sections": {category: [section]}}.
    Each section has `heading`, `entries` (with `fields`, `bullets`, `subEntries`),
    `bullets`, and `skillCategories`; every value used is a `source`.
    """
    parts = [PREAMBLE, "\n\\begin{document}\n"]
    if resume.get("header"):
        parts.append(resume["header"]["source"] + "\n")
    for category in SECTION_ORDER:
        for section in resume.get("sections", {}).get(category, []):
            parts.append(_section(category, section))
    parts.append("\n\\end{document}\n")
    return "".join(parts)


def _section(category, section):
    heading = (section.get("heading") or {}).get("source") or DEFAULT_HEADINGS[category]
    lines = [f"\n\\section{{{heading}}}"]
    if section.get("skillCategories"):
        skill_lines = [f"\\textbf{{{c['name']['source']}}}{{: {', '.join(s['source'] for s in c['skills'])}}}"
                       for c in section["skillCategories"]]
        lines += [" \\begin{itemize}[leftmargin=0.15in, label={}]", "    \\small{\\item{",
                  " \\\\\n".join("     " + line for line in skill_lines), "    }}", " \\end{itemize}"]
        return "\n".join(lines) + "\n"
    lines.append("  \\resumeSubHeadingListStart")
    for entry in section.get("entries", []):
        lines += _entry(entry)
    for bullet in section.get("bullets", []):
        lines.append(f"    \\resumeItem{{{bullet['source']}}}")
    lines.append("  \\resumeSubHeadingListEnd")
    return "\n".join(lines) + "\n"


def _entry(entry):
    fields = entry.get("fields", {})
    src = lambda name: fields.get(name, {}).get("source", "")  # noqa: E731
    if entry.get("entryType") in ("project", "subrole") or "left" in fields:
        macro = "resumeSubSubheading" if entry.get("entryType") == "subrole" else "resumeProjectHeading"
        lines = [f"    \\{macro}{{{src('left')}}}{{{src('right')}}}"]
    else:
        lines = [f"    \\resumeSubheading{{{src('topLeft')}}}{{{src('topRight')}}}"
                 f"{{{src('bottomLeft')}}}{{{src('bottomRight')}}}"]
    if entry.get("bullets"):
        lines.append("      \\resumeItemListStart")
        lines += [f"        \\resumeItem{{{b['source']}}}" for b in entry["bullets"]]
        lines.append("      \\resumeItemListEnd")
    for sub in entry.get("subEntries", []):
        lines += _entry(sub)
    return lines
