---
id: RB-BR-EAST
title: Site runbook BR-EAST
symptoms: br-east; branch east
fault_domains: site_services
---

# Site facts
- WAN circuit: CIR-4471 (NorthLink Telecom), single-homed, no backup circuit.
- Branch router: BR-EAST-RTR-01, WAN uplink Gi0/0/1, LAN trunk Gi0/0/2.
- Provider NOC (synthetic): +1-555-0100, reference circuit CIR-4471.

# Contacts and escalations
- Site lead: NOC duty officer (L2). Provider escalations: Provider Management (L3).
- Architectural reviews: Network Architecture board (L4).

# Change freeze
- No non-emergency circuit changes during business-critical backup window 13:00-15:00.
