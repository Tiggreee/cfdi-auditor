#!/usr/bin/env python3
"""Local CFDI auditor (pipeline step 1).

Reads a folder (or the SAT bulk-download ZIP) of CFDI 3.3/4.0 XML invoices,
checks the issuer RFC against the SAT 69-B list, applies deductibility
rules and classifies each expense with Llama 3.1 through Ollama (local).
Output: Excel-ready CSV.

Usage:
  python3 cfdi_auditor.py INPUT [-o report.csv] [--no-ai] [--model llama3.1:8b]
Python 3 standard library only.
"""
import argparse
import csv
import io
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

URL_69B = "http://omawww.sat.gob.mx/cifras_sat/Documents/Listado_Completo_69-B.csv"
CACHE = Path.home() / ".cache" / "cfdi_auditor"
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
RISKY_69B = {"Definitivo", "Presunto"}  # values as published by the SAT
CATEGORIES = [
    "Fuel", "Travel and meals", "Rent", "Professional fees",
    "Utilities (power, water, phone, internet)", "Office supplies",
    "IT equipment and software", "Maintenance", "Advertising",
    "Merchandise / inventory", "Freight and shipping", "Insurance",
    "Bank fees", "Other",
]
NS = {"t": "http://www.sat.gob.mx/TimbreFiscalDigital"}


def load_69b(max_days=7):
    """Download (or reuse) the 69-B list. Returns {RFC: status}."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / "69b.csv"
    stale = not path.exists() or time.time() - path.stat().st_mtime > max_days * 86400
    if stale:
        try:
            with urllib.request.urlopen(URL_69B, timeout=60) as r:
                path.write_bytes(r.read())
        except OSError as e:
            if not path.exists():
                sys.exit(f"Could not download the 69-B list: {e}")
            print(f"Warning: using cached 69-B list ({e})", file=sys.stderr)
    text = path.read_bytes().decode("latin-1")
    rfcs = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) > 3 and row[0].strip().isdigit():
            rfcs[row[1].strip().upper()] = row[3].strip()
    return rfcs


def read_xmls(source: Path):
    """Yield (name, bytes) from a folder or a ZIP."""
    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as z:
            for n in z.namelist():
                if n.lower().endswith(".xml"):
                    yield n, z.read(n)
    else:
        for p in sorted(source.rglob("*")):
            if p.suffix.lower() == ".xml":
                yield p.name, p.read_bytes()


def child(node, name):
    """Find a child by local name, regardless of namespace version."""
    for c in node:
        if c.tag.split("}")[-1] == name:
            return c
    return None


def parse(name, data):
    root = ET.fromstring(data)
    if root.tag.split("}")[-1] != "Comprobante":
        return None
    issuer = child(root, "Emisor")
    receiver = child(root, "Receptor")
    items = child(root, "Conceptos")
    stamp = root.find(".//t:TimbreFiscalDigital", NS)
    descriptions = [c.get("Descripcion", "") for c in (items if items is not None else [])]
    return {
        "file": name,
        "uuid": (stamp.get("UUID", "") if stamp is not None else "").upper(),
        "version": root.get("Version", ""),
        "date": root.get("Fecha", ""),
        "type": root.get("TipoDeComprobante", ""),
        "issuer_rfc": (issuer.get("Rfc", "") if issuer is not None else "").upper(),
        "issuer_name": issuer.get("Nombre", "") if issuer is not None else "",
        "receiver_rfc": (receiver.get("Rfc", "") if receiver is not None else "").upper(),
        "cfdi_use": receiver.get("UsoCFDI", "") if receiver is not None else "",
        "payment_form": root.get("FormaPago", ""),
        "payment_method": root.get("MetodoPago", ""),
        "total": float(root.get("Total", "0") or 0),
        "items": " | ".join(d for d in descriptions if d)[:400],
    }


def rules(c, list69b, seen):
    alerts = []
    status = list69b.get(c["issuer_rfc"])
    if status in RISKY_69B:
        alerts.append(f"ISSUER ON 69-B LIST ({status})")
    if c["uuid"] and c["uuid"] in seen:
        alerts.append(f"Duplicate UUID (see {seen[c['uuid']]})")
    seen.setdefault(c["uuid"], c["file"])
    if not c["uuid"]:
        alerts.append("Missing fiscal stamp")
    if c["version"] != "4.0":
        alerts.append(f"Version {c['version']} (current: 4.0)")
    if c["payment_form"] == "01" and c["total"] > 2000:
        alerts.append("Cash over $2,000: not deductible (LISR art. 27-III)")
    if c["payment_method"] == "PPD":
        alerts.append("PPD: payment complement required")
    if c["cfdi_use"] == "S01":
        alerts.append("Use S01: no tax effect")
    return status or "", alerts


def classify(text, model, memo):
    """Classify the line items with the local LLM; JSON output enforced."""
    if not text:
        return "Other"
    if text in memo:
        return memo[text]
    prompt = (
        "You are an accounting assistant in Mexico. Classify this invoice expense "
        f"into ONE category from this exact list: {json.dumps(CATEGORIES)}.\n"
        f"Line items (may be in Spanish): {text}\n"
        'Respond only with JSON: {"category": "..."}'
    )
    body = json.dumps({
        "model": model, "prompt": prompt, "stream": False, "format": "json",
        "options": {"temperature": 0, "num_ctx": 1024},
    }).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            cat = json.loads(json.loads(r.read())["response"]).get("category", "Other")
    except (OSError, ValueError, KeyError) as e:
        print(f"Warning: AI unavailable ({e}); marked 'Unclassified'", file=sys.stderr)
        cat = "Unclassified"
    cat = cat if cat in CATEGORIES or cat == "Unclassified" else "Other"
    memo[text] = cat
    return cat


def main():
    ap = argparse.ArgumentParser(description="Local CFDI auditor")
    ap.add_argument("source", type=Path, help="Folder with XML files or SAT bulk-download ZIP")
    ap.add_argument("-o", "--output", type=Path, default=Path("cfdi_report.csv"))
    ap.add_argument("--model", default="llama3.1:8b")
    ap.add_argument("--no-ai", action="store_true", help="Rules only, no classification")
    a = ap.parse_args()

    list69b = load_69b()
    print(f"69-B list: {len(list69b)} RFCs loaded", file=sys.stderr)
    seen, memo, rows, errors = {}, {}, [], 0
    for name, data in read_xmls(a.source):
        try:
            c = parse(name, data)
        except ET.ParseError:
            errors += 1
            continue
        if c is None:
            continue
        c["status_69b"], alerts = rules(c, list69b, seen)
        c["alerts"] = "; ".join(alerts)
        c["category"] = "-" if a.no_ai else classify(c["items"], a.model, memo)
        rows.append(c)

    fields = ["file", "uuid", "date", "type", "issuer_rfc", "issuer_name",
              "status_69b", "total", "payment_form", "payment_method", "cfdi_use",
              "category", "alerts", "items", "receiver_rfc", "version"]
    with a.output.open("w", newline="", encoding="utf-8-sig") as f:  # BOM so Excel reads UTF-8
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    flagged = sum(1 for r in rows if r["alerts"])
    print(f"{len(rows)} CFDI | {flagged} with alerts | {errors} unreadable XML -> {a.output}")


if __name__ == "__main__":
    main()
