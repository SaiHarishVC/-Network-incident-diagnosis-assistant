---
id: PB-005
title: Legitimate flow blocked by firewall policy
symptoms: backup fails; connection refused; firewall deny; blocked flow; policy deny; application cannot connect
fault_domains: firewall_policy, site_services
---

# Symptoms
- One specific application flow fails; everything else works.
- Firewall logs show repeated DENY entries for the same src/dst/port.
- Frequently follows a firewall policy change.

# Detection steps (L1 language)
1. Get the exact source IP, destination IP and port from the failing application.
2. Look the flow up in the firewall logs; a repeated DENY with a rule name is the answer.
3. Check whether a firewall change record covers this window.

# Tool plan
- get_firewall_logs(src=$src, dst=$dst, range=$window)
- get_recent_changes(scope=$fw_device, range=$window)

# Likely fault domains
- firewall_policy: repeated DENY for a known-good flow, often after policy cleanup.
- site_services: application-layer failure without matching DENY entries.

# L3 deep dive
- Compare the matched rule with the intended policy; cleanup changes often strand old rules.
- Propose a rule addition with justification; never widen policy without the security owner.

# L4 design considerations
- Rule-cleanup changes need a pre-change flow inventory and an easy rollback.
