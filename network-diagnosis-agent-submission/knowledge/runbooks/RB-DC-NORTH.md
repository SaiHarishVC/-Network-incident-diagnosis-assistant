---
id: RB-DC-NORTH
title: Site runbook DC-NORTH (data centre)
symptoms: dc-north; data centre; datacenter
fault_domains: site_services
---

# Site facts
- Core routers: DC-CORE-01 and DC-CORE-02 (redundant pair).
- Perimeter firewall: DC-FW-01 (single instance - known design gap).
- Central services: AUTH-RADIUS-01, DC-DHCP-01 (DHCP and DNS).

# Contacts and escalations
- Data-centre operations: DC duty engineer (L2).
- Identity services (RADIUS): NetOps-Identity (L3).
- Design questions: Network Architecture board (L4).

# Change freeze
- No authentication service changes without an approved rollback plan.
