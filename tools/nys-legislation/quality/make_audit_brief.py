"""Write tonight's blind-audit brief from quality/audit_brief_template.md (Dec 14 2026).

Fills {NIGHT}, {T} and {SCRATCH} (the folder of --out, where the night's sample_<night>.json must sit) and adds a 'Rulings in force' block listing every ruling heading in quality/criteria.md, so a ruling added to the
criteria reaches the auditors the same night without anyone editing the brief.
Usage: make_audit_brief.py --night YYYYMMDD[x] --out PATH"""
import argparse, os, re

HERE = os.path.dirname(os.path.abspath(__file__))


def rulings(criteria_text):
    return [m.group(1).strip() for m in re.finditer(r"(?m)^## ((?:Kind rulings|Rulings?)\b.*)$", criteria_text)]


def build(night, template, criteria_text, scratch=""):
    heads = rulings(criteria_text)
    block = "## Rulings in force (apply every one; full text in criteria.md)\n" + "\n".join("- " + h for h in heads) + "\n"
    body = template.replace("{NIGHT}", night).replace("{T}", os.path.dirname(HERE)).replace("{SCRATCH}", scratch)          # Dec 25 2026: the paths of the machine the night runs on
    anchor = "## Calibration"
    return body.replace(anchor, block + "\n" + anchor, 1) if anchor in body else body + "\n" + block


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--night", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = build(a.night, open(os.path.join(HERE, "audit_brief_template.md")).read(), open(os.path.join(HERE, "criteria.md")).read(), os.path.dirname(os.path.abspath(a.out)))
    open(a.out, "w").write(out)
    print("brief: %s (%d rulings listed)" % (a.out, len(rulings(open(os.path.join(HERE, "criteria.md")).read()))))


if __name__ == "__main__":
    main()
