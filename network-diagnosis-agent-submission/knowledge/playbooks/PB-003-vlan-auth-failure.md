---
id: PB-003
title: VLAN fails 802.1X authentication
symptoms: vlan authentication failure; 802.1x fail; eap fail; radius timeout; port unauthorized; dot1x; cannot authenticate
fault_domains: authentication_service, site_services
---

# Symptoms
- One or more switch ports stay unauthorized; clients land in the fallback VLAN.
- Switch logs show RADIUS server timeouts or EAP failures.
- Clients get no DHCP lease because authentication never completes.
- Often coincides with a change on the authentication server.

# Detection steps (L1 language)
1. Read the switch log for RADIUS timeout or DOT1X failure messages.
2. Check the RADIUS server log at the same minute; a restart or bind failure there is the root cause.
3. Check whether a change record (certificate renewal, upgrade) covers the RADIUS server in this window.

# Tool plan
- get_device_logs(device=$device, range=$window, filter=RADIUS)
- get_device_logs(device=$device, range=$window, filter=DOT1X)
- get_device_logs(device=$radius_server, range=$window)
- get_recent_changes(scope=$device, range=$window)
- get_recent_changes(scope=$radius_server, range=$window)
- get_dhcp_dns_status(site=$site)

# Likely fault domains
- authentication_service: RADIUS timeout/down at server side; switch is only the messenger.
- site_services: DHCP/DNS degradation causing auth-adjacent symptoms.

# L3 deep dive
- Verify RADIUS shared secret and certificate validity after a renewal.
- Test EAPOL from a wired test client; check server reachability (udp/1812).
- Confirm fallback VLAN policy and whether fail-open or fail-closed applies.

# L4 design considerations
- Single RADIUS instance is an authentication single point of failure; deploy secondary RADIUS.
- Certificate renewals should run in HA pairs with pre-rollover validation.
