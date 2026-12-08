"""OPS-T16 criterion 1: write the realistic-size fixtures (synthetic, deterministic).

Postings are sized from the Jobicy descriptions stored on dev (2026-12-08, 362 postings,
description bytes: min 1037, p10 3086, median 5547, p90 8542, p99 15492, max 20252):
short is about p10 and under, typical is about the median, very long is about the maximum.
Resumes use Jake's template (EB-T08) at one, two and three pages of content.
Everything is made up: no real company text, names or contact details.

    python scripts/make_limits_fixtures.py     # rewrites the files listed in TARGETS

The parser's banks for the resumes are written by its own test
(FROOP_WRITE_FIXTURES=1 python scripts/run_tests.py services/parser).
"""
import json
from itertools import cycle
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POSTINGS = ROOT / "services/matcher/fixtures/limits"
RESUMES = ROOT / "libs/experience_bank/contracts/limits"

VERBS = ["Built", "Designed", "Automated", "Reduced", "Improved", "Migrated", "Tested", "Documented",
         "Deployed", "Profiled", "Refactored", "Monitored"]
THINGS = ["a data pipeline", "an internal dashboard", "the build system", "a REST service", "the test suite",
          "a caching layer", "a scheduling tool", "the onboarding guide", "a metrics exporter", "a search index"]
TOOLS = ["Python", "Java", "Go", "TypeScript", "SQL", "Docker", "Kubernetes", "React", "Terraform", "AWS Lambda"]
RESULTS = ["cutting run time by 30\\%", "for 40 daily users", "with 95\\% test coverage", "saving 6 hours a week",
           "across 3 teams", "handling 2,000 requests a minute", "with zero downtime", "for a class of 120"]
DUTIES = ["design and build reliable backend services", "write clear tests and documentation",
          "work with product and design on small features", "review code and pair with other engineers",
          "monitor production systems and fix what breaks", "improve the performance of existing tools"]
SKILLS = ["Python or another general-purpose language", "SQL and relational databases", "Git and code review",
          "cloud services such as serverless functions", "automated testing", "REST APIs and JSON"]


def bullets(seed, count):
    verbs, things, tools, results = (cycle(x[seed % len(x):] + x[:seed % len(x)]) for x in (VERBS, THINGS, TOOLS, RESULTS))
    return [f"{next(verbs)} {next(things)} in \\textbf{{{next(tools)}}}, {next(results)}" for _ in range(count)]


def posting(name, title, paragraphs, items_per_list):
    parts = [f"<p>Example Remote Co. is hiring a {title} to join a small, friendly engineering team. "
             "This role is fully remote and open to candidates in most time zones.</p>"]
    for n in range(paragraphs):
        parts.append(f"<h3>Section {n + 1}</h3><p>In this part of the role you will "
                     + "; ".join(DUTIES[(n + k) % len(DUTIES)] for k in range(3)) + ". "
                     "We value steady, careful work and good communication over heroics.</p>")
        parts.append("<ul>" + "".join(f"<li>Experience with {SKILLS[(n + k) % len(SKILLS)]}.</li>"
                                      for k in range(items_per_list)) + "</ul>")
    parts.append("<p>We offer a learning budget, flexible hours and mentorship. Apply with a resume.</p>")
    return name, {"title": title, "description": "".join(parts)}


POSTING_SPECS = [  # (name, title, paragraphs, list items) tuned to the sizes in the module docstring
    ("posting_short", "Junior Software Engineer", 2, 3),
    ("posting_typical", "Software Engineering Intern", 9, 5),
    ("posting_long", "Entry Level Backend Engineer", 33, 6),
]

PREAMBLE = (ROOT / "libs/experience_bank/samples/clean.tex").read_text(encoding="utf-8").split("\\begin{document}")[0]


def resume(pages):
    roles, role_bullets, projects, project_bullets = {1: (3, 4, 2, 3), 2: (6, 5, 4, 4), 3: (9, 6, 6, 5)}[pages]
    out = [PREAMBLE, "\\begin{document}\n\n\\begin{center}\n    \\textbf{\\Huge \\scshape Sam Example} \\\\ \\vspace{1pt}\n"
           "    \\small 555-0100 $|$ \\href{mailto:sam@example.com}{\\underline{sam@example.com}}\n\\end{center}\n",
           "\\section{Education}\n  \\resumeSubHeadingListStart\n    \\resumeSubheading\n"
           "      {Example State University}{Springfield, ST}\n"
           "      {Bachelor of Science in Computer Science}{Aug. 2023 -- May 2027}\n  \\resumeSubHeadingListEnd\n",
           "\\section{Experience}\n  \\resumeSubHeadingListStart\n"]
    for r in range(roles):
        out.append(f"    \\resumeSubheading\n      {{Software Engineering Intern {r + 1}}}{{May 202{r % 6} -- Aug. 202{r % 6}}}\n"
                   f"      {{Sample Company {r + 1}}}{{Remote}}\n      \\resumeItemListStart\n")
        out += [f"        \\resumeItem{{{b}}}\n" for b in bullets(r, role_bullets)]
        out.append("      \\resumeItemListEnd\n")
    out.append("  \\resumeSubHeadingListEnd\n\n\\section{Projects}\n    \\resumeSubHeadingListStart\n")
    for p in range(projects):
        out.append(f"      \\resumeProjectHeading\n          {{\\textbf{{Project {p + 1}}} $|$ \\emph{{Python, SQL}}}}{{2024}}\n"
                   "          \\resumeItemListStart\n")
        out += [f"            \\resumeItem{{{b}}}\n" for b in bullets(p + 5, project_bullets)]
        out.append("          \\resumeItemListEnd\n")
    out.append("    \\resumeSubHeadingListEnd\n\n\\section{Technical Skills}\n \\begin{itemize}[leftmargin=0.15in, label={}]\n"
               "    \\small{\\item{\n     \\textbf{Languages}{: Python, Java, Go, SQL, TypeScript} \\\\\n"
               "     \\textbf{Tools}{: Git, Docker, Terraform, AWS}\n    }}\n \\end{itemize}\n")
    if pages >= 2:  # an unrecognized heading: a leftover the parser may send to Bedrock (EB-024)
        out.append("\\section{Volunteer Work}\n  \\resumeSubHeadingListStart\n")
        out += [f"    \\resumeItem{{{b}}}\n" for b in bullets(9, 4 * pages)]
        out.append("  \\resumeSubHeadingListEnd\n")
    out.append("\n\\end{document}\n")
    return "".join(out)


def targets():
    for name, title, paragraphs, items in POSTING_SPECS:
        _, row = posting(name, title, paragraphs, items)
        yield POSTINGS / f"{name}.json", json.dumps(row, indent=1, ensure_ascii=False) + "\n"
    for pages in (1, 2, 3):
        yield RESUMES / f"resume_{pages}page.tex", resume(pages)


def main():
    for path, text in targets():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"{path.relative_to(ROOT)}: {len(text.encode('utf-8'))} bytes")


if __name__ == "__main__":
    main()
