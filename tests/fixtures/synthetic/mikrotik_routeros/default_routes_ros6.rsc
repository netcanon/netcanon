# jan/02/2022 10:00:00 by RouterOS 6.49.10
# Synthetic: the default routes of a RouterOS 6 export, printed with no
# dst-address=, the second one a backup at a higher distance, beside a
# route that states its destination.
# Every address is of a documentation range (RFC 5737).
/interface ethernet
set [ find default-name=ether1 ] comment="uplink" name=ether1
set [ find default-name=ether2 ] comment="second uplink" name=ether2
set [ find default-name=ether3 ] comment="office" name=ether3
/ip address
add address=192.0.2.2/24 interface=ether1 network=192.0.2.0
add address=198.51.100.2/24 interface=ether2 network=198.51.100.0
add address=203.0.113.1/25 interface=ether3 network=203.0.113.0
/ip route
add distance=1 gateway=192.0.2.1
add distance=10 gateway=198.51.100.1
add distance=1 dst-address=203.0.113.128/25 gateway=203.0.113.9
/system identity
set name=ros6-default-routes
