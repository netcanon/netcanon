# may/01/2026 10:00:00 by RouterOS 7.13
# Synthetic: interfaces in a VRF, and what each of them routes.  The
# parser reads no VRF, so ether2, ether3 and vlan30 keep their records
# without their addresses, and vlan20, a VLAN interface no VRF names on
# a bridge that is in one, keeps its address, with a row for the bridge.
# Every address is of a documentation range (RFC 5737, RFC 3849).
/interface ethernet
set [ find default-name=ether1 ] comment="uplink" name=ether1
set [ find default-name=ether2 ] comment="customer red" name=ether2
set [ find default-name=ether3 ] comment="customer blue" mtu=9000 name=ether3
set [ find default-name=ether4 ] comment="access switch" name=ether4
/interface bridge
add name=bridge1 vlan-filtering=yes
/interface vlan
add interface=bridge1 name=vlan20 vlan-id=20
add interface=bridge1 name=vlan30 vlan-id=30
/interface vrrp
add interface=ether2 name=vrrp7 priority=110 vrid=7
/ip pool
add name=pool-red ranges=198.51.100.10-198.51.100.50
/ip dhcp-server
add address-pool=pool-red interface=ether2 name=dhcp-red
/ip vrf
add interfaces=ether2,vlan30 name=red
add interfaces=ether3,bridge1 name=blue
/interface bridge port
add bridge=bridge1 interface=ether4
/interface bridge vlan
add bridge=bridge1 tagged=bridge1,ether4 vlan-ids=20,30
/ip address
add address=192.0.2.1/24 interface=ether1
add address=198.51.100.1/25 interface=ether2
add address=198.51.100.126/32 interface=vrrp7
add address=198.51.100.129/25 interface=ether3
add address=203.0.113.1/25 interface=vlan20
add address=203.0.113.129/25 interface=vlan30
/ipv6 address
add address=2001:db8:2::1/64 advertise=no interface=ether2
/ip dhcp-server network
add address=198.51.100.0/25 gateway=198.51.100.1
/ip route
add dst-address=0.0.0.0/0 gateway=192.0.2.254
add dst-address=10.20.0.0/16 gateway=198.51.100.9 routing-table=red
add dst-address=10.30.0.0/16 gateway=ether3
/system identity
set name=ros-vrf
