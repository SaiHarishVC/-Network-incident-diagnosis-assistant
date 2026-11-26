---
id: PB-001
title: Branch site cannot reach the data centre
symptoms: branch loses data centre; site down; uplink flap; ospf neighbor down; wan circuit down; branch offline
fault_domains: provider_circuit, routing_adjacency, wan_congestion
---

# Symptoms
- Branch users report complete loss of access to data-centre applications.
- Branch router WAN interface flapping (link down/up repeated within minutes).
- OSPF adjacency to the data-centre core drops at nearly the same timestamp as the flap.
- Interface counters show CRC or input errors climbing before the flap.

# Detection steps (L1 language)
1. Confirm the branch router WAN interface status and whether it has flapped.
2. Confirm the OSPF neighbour towards the data centre went down at the same minute.
3. If both are true at nearly the same time on connected devices, treat them as ONE incident.
4. Check the WAN circuit record for a provider-reported fibre degrade.

# Tool plan
- get_topology(site=$site)
- get_interface_stats(device=$branch_router, interface=$uplink)
- get_routing_state(device=$branch_router)
- get_device_logs(device=$branch_router, range=$window, filter=UPDOWN)
- get_device_logs(device=$branch_router, range=$window, filter=OSPF)
- get_recent_changes(scope=$branch_router, range=$window)

# Likely fault domains
- provider_circuit: flaps plus CRC/input errors plus optical degradation point at the physical circuit or provider equipment.
- routing_adjacency: OSPF drop alone, with a stable interface, points at routing.
- wan_congestion: errors without down-events point at saturation, not failure.

# Provider escalation
- Circuit CIR-4471 terminates on NorthLink Telecom; reference the circuit ID and the first flap timestamp.
- Request optical levels and a loopback test from the provider NOC before dispatching an engineer.

# L3 deep dive
- Correlate flap timestamps against provider maintenance windows and power events.
- Capture optical RX/TX power trend; sustained degradation predicts hard failure.
- Check whether the dead timer expired before or after the physical down event.

# L4 design considerations
- A single-homed branch (one WAN circuit, one router) has no exit redundancy: any circuit fault is site-down.
- Evaluate dual-circuit or LTE backup, BGP dual-homing, and proactive circuit degradation alerts.
