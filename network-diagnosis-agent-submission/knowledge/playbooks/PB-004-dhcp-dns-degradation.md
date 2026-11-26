---
id: PB-004
title: DHCP or DNS degradation at a site
symptoms: no ip address; apipa; dhcp exhausted; dns fails; cannot resolve; no lease; 169.254
fault_domains: dhcp_dns, site_services, provider_circuit
---

# Symptoms
- Clients show APIPA (169.254.x.x) addresses or fail to renew leases.
- DHCP scope utilisation at 95%+ or exhausted; DISCOVERs dropped.
- DNS resolution slow or failing for internal records.

# Detection steps (L1 language)
1. Ask one affected client for its IP; 169.254.x.x means no DHCP reply.
2. Check the DHCP scope utilisation and whether the relay is reachable.
3. If the relay is unreachable, check the WAN path FIRST before blaming DHCP.

# Tool plan
- get_topology(site=$site)
- get_dhcp_dns_status(site=$site)
- get_device_logs(device=$dhcp_server, range=$window)
- get_device_logs(device=$branch_router, range=$window)
- get_recent_changes(scope=$site, range=$window)

# Likely fault domains
- dhcp_dns: scope exhausted or service down at the DHCP/DNS server.
- provider_circuit: relay unreachable because the WAN path is down (circuit problem, not DHCP).

# L3 deep dive
- Compare lease duration and scope growth; exhaustion is predictable from trend.
- Check relay IP correctness and helper configuration after recent changes.

# L4 design considerations
- Scope exhaustion is a capacity event: enlarge scope or segment the network.
- DNS/DHCP services should be replicated with anycast or secondary servers.
