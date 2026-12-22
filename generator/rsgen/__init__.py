"""rsgen — audit network gear, emit rackscape faceplate specs.

Pipeline (mirrors the rackscape split: this side knows evidence, the
renderer side knows geometry):

    inventory.json            what exists: devices, drivers, layouts, VLANs
        |  collect            talk to devices (SNMP / web firmware), raw dumps
        v                     + normalized per-port evidence
    raw/<dev>.evidence.json
        |  build              pure, offline, deterministic
        v
    specs/<dev>.json          rackscape spec -> `rsgen check` -> renderer
"""
__version__ = '0.1.0'
