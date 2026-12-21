"""Check the Secret contract in README.md against a rendered chart.

Usage: python3 -I contract.py README.md RENDERED.yaml

The contract table (between the "secret-contract" markers in README.md)
lists every Secret the workloads mount or read, with its keys. Each
rendered reference (secretName, secretKeyRef, secretRef, imagePullSecrets) must name a
contract Secret, each secretKeyRef or items key must be one of that
Secret's keys, and each contract Secret must be referenced: a renamed or
dropped Secret fails here instead of at pod start in staging.
"""

import re
import sys

BEGIN = "<!-- secret-contract:begin -->"
END = "<!-- secret-contract:end -->"


def contract(readme):
    text = open(readme, encoding="utf-8").read()
    if BEGIN not in text or END not in text:
        sys.exit(f"contract.py: {readme} has no {BEGIN} ... {END} table")
    table = text.split(BEGIN, 1)[1].split(END, 1)[0]
    secrets = {}
    for line in table.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or not cells[0].startswith("`"):
            continue
        name = cells[0].strip("`")
        keys = set(re.findall(r"`([^`]+)`", cells[2]))
        if not keys:
            sys.exit(f"contract.py: {name} lists no keys")
        secrets[name] = keys
    if not secrets:
        sys.exit("contract.py: the contract table is empty")
    return secrets


def references(rendered):
    """(secret, key or None) pairs from the rendered manifests."""
    refs = []
    lines = open(rendered, encoding="utf-8").read().splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        m = re.match(r"-?\s*secretName:\s*\"?([^\s\"]+)\"?$", stripped)
        if m:
            name = m.group(1)
            keys = []
            # items: [- key: k, path: p] that follow at the same block.
            for nxt in lines[i + 1 :]:
                n_indent = len(nxt) - len(nxt.lstrip())
                if nxt.strip() and n_indent < indent:
                    break
                k = re.match(r"\s*-?\s*key:\s*\"?([^\s\"]+)\"?$", nxt)
                if k:
                    keys.append(k.group(1))
            if keys:
                refs.extend((name, k) for k in keys)
            else:
                refs.append((name, None))
            continue
        if stripped == "imagePullSecrets:":
            for nxt in lines[i + 1 :]:
                n = re.match(r"\s*-\s*name:\s*\"?([^\s\"]+)\"?$", nxt)
                if not n:
                    break
                refs.append((n.group(1), None))
            continue
        if re.match(r"-?\s*(secretKeyRef|secretRef):\s*$", stripped):
            name = key = None
            for nxt in lines[i + 1 : i + 4]:
                n = re.match(r"\s*name:\s*\"?([^\s\"]+)\"?$", nxt)
                k = re.match(r"\s*key:\s*\"?([^\s\"]+)\"?$", nxt)
                name = n.group(1) if n else name
                key = k.group(1) if k else key
            if name is None:
                sys.exit(f"contract.py: line {i + 1}: {stripped} without a name")
            refs.append((name, key))
    return refs


def main():
    readme, rendered = sys.argv[1:3]
    secrets = contract(readme)
    refs = references(rendered)
    errors = []
    used = set()
    for name, key in refs:
        if name not in secrets:
            errors.append(f"{name}: referenced by the chart but not in the contract")
            continue
        used.add(name)
        if key is not None and key not in secrets[name]:
            errors.append(f"{name}: key {key!r} is not in the contract ({sorted(secrets[name])})")
    for name in sorted(set(secrets) - used):
        errors.append(f"{name}: in the contract but no workload references it")
    if errors:
        sys.exit("contract.py:\n  " + "\n  ".join(errors))
    print(f"contract: {len(secrets)} Secrets, {len(refs)} references match")


main()
