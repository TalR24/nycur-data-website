"""Dec 29 2026: ruling X-22, a privacy limit on a report is never its own record. Run: python3 pipeline/tests/test_privacy_limits_20261229.py"""
import json, os, sys
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import extract_obligations as eo


def test_limits():
    t = eo.privacy_limit_only
    for q in ("No information that is otherwise required to be reported pursuant to this section shall be reported in a manner that would violate any applicable provision of federal, state, or local law relating to the privacy of information.",
              "No report required by this section shall contain personally identifiable information.",
              "No report required pursuant to this section shall contain personally identifiable information. If any category requested contains between 1 and 5 individuals, the number of such individuals shall be replaced with a symbol.",
              "Except as otherwise provided in this section, no report required by subdivision b of this section shall contain personal identifying information.",
              "Reports required under this subchapter shall only contain information in the aggregate and shall not contain any personally identifiable information.",
              "The report shall not name or identify any contracting entity.",
              "The service shall report information required by subdivision b of this section in a manner that does not jeopardize the confidentiality of an incarcerated pregnant person.",
              "Such report shall not include personal identifying information of any borrower.",
              "Any {{personally identifying}} information shall not be included on the website.",
              "d. No report required by this section shall contain personally identifiable information.",
              "Such annual report shall not contain personally identifiable information.",
              "If a category contains between 1 and 5 students, or contains a number that would allow the number of individuals in another category that is five or fewer to be deduced, the number shall be replaced with a symbol.",
              "A category that contains zero students shall be reported as zero, unless such reporting would violate any applicable provision of federal, state or local law relating to the privacy of student information.",
              "shall be reported or be made available electronically in a manner that would violate any applicable provision of federal, state or local law related to the privacy of information",
              "The department shall redact all personally identifying information prior to posting the reports on the department's website.",
              "prior to furnishing any return, the commissioner shall redact any information the disclosure of which, in the judgment of the commissioner, would constitute an unwarranted invasion of personal privacy",
              "Such publishing shall not include the names and addresses of individual donors to covered entities nor shall such publishing include the covered entity's Internal Revenue Service Form 990 Schedule B. The secretary shall report",
              "A law enforcement agency responding to a request for law enforcement disciplinary records shall redact any portion of such record containing the information specified in subdivision two-b prior to disclosing such record under this article.",
              "The report must not contain personally identifiable information.",
              "The agency shall not include personally identifiable information in any report.",
              "The conflicts of interest board shall not post the names of donors that are the subject of such appeal pending a final judicial determination."):
        assert t(q), q


def test_orders_kept():
    t = eo.privacy_limit_only
    for q in ("The designated agency shall publish the data contained in the pay reports submitted by covered employers in the aggregate, and only in a manner that does not reveal any particular covered employer's or employee's identity.",
              "Such report shall not contain any individually identifiable information and shall be provided to the Office of Mental Health upon completion.",
              "The department shall keep the identity of any complainant confidential unless disclosure is necessary to resolve the investigation or is otherwise required by law.",
              "Such database shall be publicly accessible on the city's website and through the department's website, shall not include personally identifiable information and shall comply with all provisions of this chapter.",
              "The website shall contain a privacy policy that is prominently posted and written in plain language that informs website visitors of any personal information that is being collected.",
              "All contact tracing information shall be kept confidential by any contact tracer and contact tracing entity",
              "Such report shall include the number of complaints by district, but shall not include any personally identifiable information.",
              "Such report shall identify each facility inspected and shall not include any personally identifiable information.",
              "No report shall contain personally identifiable information. The commissioner may waive this requirement.",
              "The data shall not include personal identifying information; the commissioner must post it monthly.",
              "No report shall contain personally identifiable information. The department shall post each report online with any count under five replaced with a symbol.",
              "Data collected shall be used for research or statistical purposes only and shall not contain information that may reveal the identity of any individual.",
              "The program shall utilize necessary technologies to ensure that photographs shall not include images that identify the driver.",
              "The board shall remove any member who fails to attend three meetings.",
              "The department shall redact any identifying information and post the report on its website.",
              "Before posting such report, the department shall remove identifying information and notify each affected person.",
              "Before making a decision on an application, the department shall remove the hazardous material from the site.",
              "The website shall only use names of streets approved by the council.",
              "Such data shall not include personally identifiable information and the department will update it monthly.",
              "The report shall include the number of complaints received", "", None):
        assert not t(q), q


def test_none_stored():
    rows = [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]
    assert not [o["obligation_id"] for o in rows if eo.privacy_limit_only(o.get("quote"))]


def test_no_bracketed_twins():
    """A sentence is stored once, never a second time with the law's struck-out words in brackets."""
    import re
    rows = [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]
    seen = {}
    for o in rows:
        k = (o["matter_id"], o["agency"], o["kind"], re.sub(r"\W+", " ", re.sub(r"\[[^\]]*\]", " ", o["quote"])).lower().strip())
        seen.setdefault(k, []).append(o)
    assert not [[t["obligation_id"] for t in v] for v in seen.values() if len({t["quote"] for t in v}) > 1 and any("[" in t["quote"] for t in v)]


if __name__ == "__main__":
    fs = [f for n, f in list(globals().items()) if n.startswith("test_")]
    for f in fs:
        f()
    print("%d passed, 0 failed" % len(fs))
