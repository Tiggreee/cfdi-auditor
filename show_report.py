import csv,sys
rows=list(csv.DictReader(open(sys.argv[1],encoding="utf-8-sig")))
cols=[("file",11),("issuer_rfc",14),("total",9),("category",18),("alerts",52)]
print("  ".join(c.ljust(w) for c,w in cols)); print("  ".join("-"*w for _,w in cols))
for r in rows: print("  ".join(str(r[c])[:w].ljust(w) for c,w in cols))
