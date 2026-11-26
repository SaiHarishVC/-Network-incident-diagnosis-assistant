---
id: PB-002
title: WAN packet loss and saturation
symptoms: packet loss; slow wan; jitter; qos drops; latency; shaper drops; branch slow but up
fault_domains: wan_congestion, provider_circuit
---

# Symptoms
- Branch feels slow; applications time out intermittently, but the site is not down.
- Interface stays up; no flaps; OSPF adjacency stays FULL.
- Shaper/QoS drops climb on the WAN uplink; ingress utilisation above 85%.

# Detection steps (L1 language)
1. Confirm the WAN interface is up and the routing adjacency is FULL.
2. Look at utilisation and QoS drop counters on the WAN interface.
3. If the interface never went down, this is NOT a circuit failure; it is saturation.

# Tool plan
- get_topology(site=$site)
- get_interface_stats(device=$branch_router, interface=$uplink)
- get_device_logs(device=$branch_router, range=$window, filter=QoS)
- get_routing_state(device=$branch_router)
- get_recent_changes(scope=$branch_router, range=$window)

# Likely fault domains
- wan_congestion: sustained high utilisation with QoS drops and stable protocol state.
- provider_circuit: packet loss WITH errors (CRC) and no congestion, possible media fault.

# L3 deep dive
- Identify which QoS class drops (bulk vs voice vs business).
- Compare utilisation against circuit bandwidth and known backup windows.
- Consider a temporary traffic-prioritisation or bandwidth-on-demand request.

# L4 design considerations
- Persistent >80% peak utilisation is a capacity-planning trigger, not an ops incident.
- Model application growth against circuit bandwidth; plan upgrade before saturation.
