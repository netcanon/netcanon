"""The skips a whole test tier is allowed, by module and reason, on Linux.

Read by ``tests/skip_pin.py``.  A skip that is meant is added here in the
commit that adds it, and one that is mended is taken out in the commit that
mends it.  What a skip's reason says about the product belongs in the test
that skips.
"""

from __future__ import annotations

ALLOWED: dict[str, dict[tuple[str, str], int]] = {
    "unit": {
        (
            "tests/unit/migration/test_a_number_counted_from_1.py",
            "aruba_aoscx has the two names apart",
        ): 1,
        (
            "tests/unit/migration/test_a_number_counted_from_1.py",
            "mikrotik_routeros has no name for MgmtEth0/RP0/CPU0/0",
        ): 1,
        (
            "tests/unit/migration/test_a_number_counted_from_1.py",
            "mikrotik_routeros has no name for fxp0",
        ): 1,
        (
            "tests/unit/migration/test_a_number_counted_from_1.py",
            "mikrotik_routeros has the two names apart",
        ): 2,
        (
            "tests/unit/migration/test_a_typed_password_is_not_a_hash.py",
            "read as `fortios:ENC ...` until #533",
        ): 1,
        (
            "tests/unit/migration/test_a_typed_password_is_not_a_hash.py",
            "the RouterOS parser reads no `password=`",
        ): 1,
        (
            "tests/unit/migration/test_a_typed_password_is_not_a_hash.py",
            "the target takes no typed password",
        ): 2,
        (
            "tests/unit/migration/test_a_virtual_interface_is_its_vendors_own.py",
            "a config to its own codec is no translation",
        ): 2,
        (
            "tests/unit/migration/test_a_vyos_node_with_nothing_under_it.py",
            "the target renders no NTP server",
        ): 1,
        (
            "tests/unit/migration/test_a_vyos_node_with_nothing_under_it.py",
            "the target writes no name: see the test after this class",
        ): 1,
        (
            "tests/unit/migration/test_client_port_classify_drift.py",
            "mikrotik_routeros.classify_port_name('gre-tunnel1') returned 'unknown' — codec doesn't recognise"
            " this name shape. Corpus row documents what the IDEAL classifier would return; skip is OK.",
        ): 1,
        (
            "tests/unit/migration/test_client_port_classify_drift.py",
            "mikrotik_routeros.classify_port_name('ipip-t1') returned 'unknown' — codec doesn't recognise "
            "this name shape. Corpus row documents what the IDEAL classifier would return; skip is OK.",
        ): 1,
        (
            "tests/unit/migration/test_client_port_classify_drift.py",
            "mikrotik_routeros.classify_port_name('vlan10') returned 'unknown' — codec doesn't recognise this"
            " name shape. Corpus row documents what the IDEAL classifier would return; skip is OK.",
        ): 1,
        (
            "tests/unit/migration/test_client_port_classify_drift.py",
            "mikrotik_routeros.classify_port_name('vlan100') returned 'unknown' — codec doesn't recognise "
            "this name shape. Corpus row documents what the IDEAL classifier would return; skip is OK.",
        ): 1,
        (
            "tests/unit/migration/test_client_port_classify_drift.py",
            "opnsense.classify_port_name('ovpn_server1') returned 'unknown' — codec doesn't recognise this "
            "name shape. Corpus row documents what the IDEAL classifier would return; skip is OK.",
        ): 1,
        (
            "tests/unit/migration/test_codec_header_certainty.py",
            "mock: internal test codec declares no 'Certainty:' line",
        ): 1,
        (
            "tests/unit/migration/test_cross_codec_matrix.py",
            "mock codec uses a non-canonical flat-dict tree",
        ): 52,
        (
            "tests/unit/migration/test_cross_codec_matrix.py",
            "self-pair covered by per-codec round-trip tests",
        ): 28,
        (
            "tests/unit/migration/test_port_name_universe.py",
            "carries Junos apply-groups, whose verbatim bodies a rename clears by design",
        ): 10,
        (
            "tests/unit/migration/test_port_name_universe.py",
            "no two physical ports (or two LAGs) of one name shape",
        ): 32,
        (
            "tests/unit/migration/test_port_name_universe.py",
            "no two ports of one shape that the config calls by their hardware names: a LAG is no port of a "
            "device, and a port an operator named is not moved onto one here",
        ): 1,
        (
            "tests/unit/migration/test_radius_secret_portability.py",
            "same-vendor round-trip is covered separately",
        ): 2,
        (
            "tests/unit/migration/test_real_captures.py",
            "known round-trip gap: an NTP server read with its empty `{ }` node (#532)",
        ): 1,
        (
            "tests/unit/migration/test_real_captures.py",
            "known round-trip gap: trap hosts whose every community is restricted are review lines",
        ): 1,
        (
            "tests/unit/test_changelog.py",
            "no git tags available (shallow / tarball checkout) — tag↔changelog check skipped",
        ): 1,
        (
            "tests/unit/test_release_leg.py",
            "not a git checkout",
        ): 1,
    },
    "integration": {
        (
            "tests/integration/test_configs_api.py",
            "Asserts os.startfile call args; Windows-specific path.",
        ): 1,
        (
            "tests/integration/test_configs_api.py",
            "Mocks os.startfile to raise; Windows-specific path.",
        ): 1,
        (
            "tests/integration/test_configs_api.py",
            "os.startfile is the Windows-only path; Linux uses xdg-open and macOS uses 'open' via subprocess."
            "  Cross-platform coverage of the success path lives in the desktop-tier tests where the "
            "subprocess.run mock pattern is shared.",
        ): 1,
    },
}

#: These two read the git history, so they skip only in a checkout without
#: it (a container, a tarball) and CI, with its full history, may not skip them.
ONLY_WITHOUT_GIT: frozenset[tuple[str, str]] = frozenset({
    (
        "tests/unit/test_changelog.py",
        "no git tags available (shallow / tarball checkout) — tag↔changelog check skipped",
    ),
    (
        "tests/unit/test_release_leg.py",
        "not a git checkout",
    ),
})
