"""Rebuild symptom_index.json.gz after a change in kb/symptoms.py or in the bundled fault code data: python -m autocan.kb.data.build_symptoms"""
import gzip
import json

from .. import symptoms

if __name__ == "__main__":
    raw = json.dumps(symptoms.build_index(), separators=(",", ":"), sort_keys=True).encode()
    symptoms.INDEX.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(f"{symptoms.INDEX.name}: {len(raw)} bytes")
