from pathlib import Path
import json, sys

def read_single_fasta(path):
    header=None; chunks=[]
    for raw in Path(path).read_text().splitlines():
        line=raw.strip()
        if not line: continue
        if line.startswith(">"):
            if header is not None: raise SystemExit("example accepts exactly one FASTA record")
            header=line[1:].strip()
        else:
            if header is None: raise SystemExit("sequence before FASTA header")
            chunks.append(line)
    sequence="".join(chunks).upper()
    if not header or not sequence or any(c not in "ACGT" for c in sequence): raise SystemExit("invalid single-record DNA FASTA")
    return {"target_id": header.split()[0], "target_name": header, "sequence": sequence}

if len(sys.argv)!=4: raise SystemExit("usage: prepare_headless_request.py TEMPLATE INPUT.fa OUTPUT.json")
request=json.loads(Path(sys.argv[1]).read_text())
if request.get("schema") != "SPD_HEADLESS_REQUEST_V1": raise SystemExit("wrong template schema")
request["targets"]=[read_single_fasta(sys.argv[2])]
Path(sys.argv[3]).write_text(json.dumps(request,indent=2,sort_keys=True)+"\n")
