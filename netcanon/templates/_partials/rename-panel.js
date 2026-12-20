  /* ── Rename-modal supplementary panels ────────────────────────────────
   * Preview + summary renderers — the "what would this do?" views
   * that live alongside the rename table inside the modal.  They
   * re-render on every user override so operators see the effect of
   * their changes before clicking Apply.
   *
   * Both functions depend on module-scope state declared in
   * migrate.html:
   *
   *   _lastJob               — most recent server job response
   *   _renameUserMap         — {source_name: target_name | null}
   *
   * And module-scope helpers:
   *
   *   renderFitCheck()       — inline fit-check banner (in
   *                            _partials/fit-check.js; called at the end of
   *                            renderRenameSummary so the banner
   *                            refreshes on every state change)
   * ────────────────────────────────────────────────────────────────── */

  /** Client-side approximation of the target output with current
   *  user overrides applied via whole-word string replacement.  Not
   *  canonical — the Apply button re-runs the server-side render
   *  for the authoritative result — but gives the operator an
   *  immediate "here's what this change looks like" view. */
  function renderRenamePreview() {
    var preview = document.getElementById('mig-rename-preview');
    if (!preview || !_lastJob) return;
    var text = _lastJob.rendered || '';
    // Combined map = applied (baseline) with user overrides layered on top.
    var appliedBaseline = {};
    if (_lastJob.port_renames) {
      Object.keys(_lastJob.port_renames).forEach(function(src) {
        // Server already rewrote the rendered text; for preview we
        // want to show the user's FURTHER edits relative to that.
        // So baseline = identity mapping for already-rewritten names.
      });
    }
    // Apply overrides: replace occurrences of (currently-effective
    // target) with the user's chosen name.
    var effective = {};
    Object.keys(_renameUserMap).forEach(function(src) {
      // The rendered text already shows auto-target; user override
      // means "replace that auto-target with my chosen name".
      var autoTarget = _lastJob.port_renames
        ? _lastJob.port_renames[src]
        : src;
      var userTarget = _renameUserMap[src];
      if (autoTarget && userTarget && autoTarget !== userTarget) {
        effective[autoTarget] = userTarget;
      } else if (!autoTarget && userTarget) {
        // Source wasn't auto-rewritten; replace source in text.
        effective[src] = userTarget;
      }
    });
    Object.keys(effective).forEach(function(from) {
      // Word-boundary replacement to avoid partial matches (e.g.
      // "Trk1" inside "Trk10").
      var esc = from.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      var re = new RegExp('(^|[^A-Za-z0-9/_.-])' + esc
                          + '([^A-Za-z0-9/_.-]|$)', 'g');
      text = text.replace(re, '$1' + effective[from] + '$2');
    });

    // VLAN + local-user rename previews — same whole-word
    // substitution technique.  Scope is strictly RENAMES (drops
    // require stanza-level removal which isn't safe client-side;
    // Apply is the authoritative re-render for those).
    //
    // Baseline: server already rewrote the text for any entries in
    // _lastJob.vlan_renames / local_user_renames.  User overrides
    // are interpreted as "replace the CURRENTLY-EFFECTIVE target
    // with my chosen value" — same idiom as ports above.
    function applySubstitutionPreview(userMap, appliedMap) {
      if (!userMap || typeof userMap !== 'object') return;
      var subs = Object.create(null);
      // The job's map read by a name: its own entries only.
      var applied = _nameMap(appliedMap);
      Object.keys(userMap).forEach(function(src) {
        var userTarget = userMap[src];
        if (userTarget === null || userTarget === undefined) return;
        var srcKey = String(src);
        var autoTarget = applied[srcKey] !== undefined ? String(applied[srcKey]) : srcKey;
        var tgtStr = String(userTarget);
        if (autoTarget === tgtStr) return;  // no-op
        subs[autoTarget] = tgtStr;
      });
      Object.keys(subs).forEach(function(from) {
        var esc = from.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        var re = new RegExp('(^|[^A-Za-z0-9/_.-])' + esc
                            + '([^A-Za-z0-9/_.-]|$)', 'g');
        text = text.replace(re, '$1' + subs[from] + '$2');
      });
    }
    applySubstitutionPreview(
      _renameVlanUserMap,
      _lastJob && _lastJob.vlan_renames,
    );
    applySubstitutionPreview(
      _renameLocalUserMap,
      _lastJob && _lastJob.local_user_renames,
    );
    // SNMP community rename preview — shares the same
    // whole-word-substitution technique as VLAN / local_users.  Drops
    // (a community cleared) still require a server re-render since
    // its lines disappear; preview just shows the rename case.
    applySubstitutionPreview(
      _renameSnmpCommunityMap,
      _lastJob && _lastJob.snmp_community_renames,
    );
    // SNMPv3 USM user rename preview — list-oriented, same
    // whole-word-substitution as local_users.  Drops (user removal)
    // require a server re-render since the whole user stanza
    // disappears on render.
    applySubstitutionPreview(
      _renameSnmpV3UserMap,
      _lastJob && _lastJob.snmpv3_user_renames,
    );
    // NTP / DNS / syslog / RADIUS servers and SNMP trap hosts are not
    // substituted here.  An address of a
    // server is often in other lines of the output too (a route, an
    // access list), which Apply leaves as they are: a substitution
    // would show a change Apply does not make.  The preview shows a
    // server rename once it is applied.

    preview.textContent = text;
  }

  /** Why Apply is held, as the last summary found it, or ''. */
  function applyHeldBy() { return _applyHeldReason; }

  /** Summary line above the rename modal's Apply button.  Reports:
   *    * total auto-applied renames from the server
   *    * user override count
   *    * drop count (auto + user, minus user-verbatim-keeps)
   *    * warning count (from server)
   *    * collision count (targets assigned to more than one source)
   *
   *  Also disables the Apply button when collisions exist — the
   *  rendered output would have duplicated port stanzas which is
   *  never the operator's intent — and says why beside it, in its
   *  title and in ``#mig-rename-apply-why``.  Triggers
   *  renderFitCheck() at the end so the hardware-capacity banner
   *  refreshes in lockstep. */
  function renderRenameSummary() {
    var summ = document.getElementById('mig-rename-summary');
    if (!summ || !_lastJob) return;
    var auto = _lastJob.port_renames
      ? Object.keys(_lastJob.port_renames).length : 0;
    // Effective drop set = auto-drops from server + user drops -
    // user overrides that reverse auto-drops (verbatim-keep or
    // explicit rename).
    var autoDroppedSet = new Set(_lastJob.port_drops || []);
    var autoDrops = Array.from(autoDroppedSet).filter(function(k) {
      // If user hasn't touched the row, the auto-drop stands.
      // If user has a non-null value in the map (verbatim keep or
      // rename), the auto-drop is reversed.
      return _renameUserMap[k] === undefined;
    }).length;
    var userDrops = Object.keys(_renameUserMap).filter(function(k) {
      return _renameUserMap[k] === null;
    }).length;
    var drops = autoDrops + userDrops;
    var overrides = Object.keys(_renameUserMap).filter(function(k) {
      return _renameUserMap[k] !== null;
    }).length;
    var warnings = (_lastJob.warnings || []).length;

    // Collision count re-compute.  Dropped sources don't contribute
    // (they won't reach the target).
    var targetSources = Object.create(null);
    var seenSources = new Set();
    function tally(src, tgt) {
      if (!tgt || seenSources.has(src)) return;
      seenSources.add(src);
      if (!targetSources[tgt]) targetSources[tgt] = [];
      targetSources[tgt].push(src);
    }
    Object.keys(_renameUserMap).forEach(function(src) {
      if (_renameUserMap[src] === null) return;  // dropped
      tally(src, _renameUserMap[src]);
    });
    if (_lastJob.port_renames) {
      Object.keys(_lastJob.port_renames).forEach(function(src) {
        if (_renameUserMap[src] === undefined) {
          tally(src, _lastJob.port_renames[src]);
        }
      });
    }
    // A name the config uses that was neither renamed nor dropped
    // keeps its own name -- which an override may not also take.
    // That holds for a LAG or a loopback as for a port.  Counted
    // only against an entry of the operator's: where the
    // translator itself put a name on an unchanged name, that is
    // the job as it came back, and holding Apply for it would hold
    // every other edit too.
    var ownTargets = new Set();
    Object.keys(_renameUserMap).forEach(function(src) {
      if (_renameUserMap[src]) ownTargets.add(_renameUserMap[src]);
    });
    (_lastJob.source_ports || []).concat(_lastJob.source_other_names || [])
      .forEach(function(src) {
        if (_renameUserMap[src] === undefined && !autoDroppedSet.has(src)
            && ownTargets.has(src)) {
          tally(src, src);
        }
      });
    var collisions = 0;
    // The same count, of targets an entry of the operator's points at.
    var ownCollisions = 0;
    var firstShared = '';
    var firstOwnShared = '';
    // The job says itself which names it wrote as one interface --
    // under a port plan, the plan of the hardware ports and the job
    // of every other name -- and for the rows it was made with it is
    // the authority: a Junos ``lo0.0`` beside ``lo0`` ends on the
    // loopback's own name and is not a second interface, and
    // counting the pair held Apply on a job the server called
    // completed.  What was typed since is in no job yet, and is
    // counted as it always was.  (rename-table.js marks the rows by
    // the same rule.)
    var jobFused = (typeof jobFusedRows === 'function')
      ? jobFusedRows() : Object.create(null);
    Object.keys(targetSources).forEach(function(t) {
      var sources = targetSources[t];
      if (sources.length <= 1) return;
      var counted = sources.length;
      if (typeof portRowAsSent === 'function' && sources.every(portRowAsSent)) {
        counted = sources.filter(function(src) { return jobFused[src]; }).length;
        if (counted <= 1) return;
      }
      collisions += counted;
      if (!firstShared) firstShared = t;
      if (ownTargets.has(t)) {
        ownCollisions += counted;
        if (!firstOwnShared) firstOwnShared = t;
      }
    });

    // VLAN-category totals — parallel port stats.  Counted from
    // the user map so the summary moves with the operator's edits
    // BEFORE they click Apply (post-Apply, the server's job.vlan_*
    // fields also populate).
    var vlanOverrides = 0, vlanDrops = 0;
    if (typeof _renameVlanUserMap === 'object' && _renameVlanUserMap) {
      Object.keys(_renameVlanUserMap).forEach(function(k) {
        if (_renameVlanUserMap[k] === null) vlanDrops += 1;
        else vlanOverrides += 1;
      });
    }
    // Server-side auto-applied VLAN rewrites (from a prior Apply
    // round-trip) count toward the summary too.
    var vlanAuto = (_lastJob && _lastJob.vlan_renames)
      ? Object.keys(_lastJob.vlan_renames).length : 0;

    // Local-users category totals — same pattern as VLANs above.
    var userOverrides = 0, userDrops = 0;
    if (typeof _renameLocalUserMap === 'object' && _renameLocalUserMap) {
      Object.keys(_renameLocalUserMap).forEach(function(k) {
        if (_renameLocalUserMap[k] === null) userDrops += 1;
        else userOverrides += 1;
      });
    }
    var userAuto = (_lastJob && _lastJob.local_user_renames)
      ? Object.keys(_lastJob.local_user_renames).length : 0;

    // SNMP-community category totals — scalar canonical surface so
    // the counts are 0/1, but using the same shape as ports / VLANs /
    // users keeps the summary renderer symmetric.
    var snmpOverrides = 0, snmpDrops = 0;
    if (typeof _renameSnmpCommunityMap === 'object' && _renameSnmpCommunityMap) {
      Object.keys(_renameSnmpCommunityMap).forEach(function(k) {
        if (_renameSnmpCommunityMap[k] === null) snmpDrops += 1;
        else snmpOverrides += 1;
      });
    }
    var snmpAuto = (_lastJob && _lastJob.snmp_community_renames)
      ? Object.keys(_lastJob.snmp_community_renames).length : 0;

    // Collision counts for VLANs + users — parity with the port
    // collision logic above so collisions in ANY pane disable Apply.
    // Rationale: feature-parity with ports pane.  Even though the
    // server auto-merges VLAN + user collisions (union-by-policy),
    // a collision almost always indicates operator confusion or
    // typo — better to block Apply and let them explicitly resolve
    // than to ship silently-merged output.
    function countCollisions(userMap, autoMap, dropsSet) {
      if (!userMap && !autoMap) return 0;
      var hits = Object.create(null);
      var seen = new Set();
      function t(src, tgt) {
        if (tgt === null || tgt === undefined) return;
        if (seen.has(src)) return;
        seen.add(src);
        hits[tgt] = (hits[tgt] || 0) + 1;
      }
      if (userMap) {
        Object.keys(userMap).forEach(function(s) { t(s, userMap[s]); });
      }
      if (autoMap) {
        Object.keys(autoMap).forEach(function(s) {
          if (userMap && userMap[s] !== undefined) return;
          if (dropsSet && dropsSet.has(s)) return;
          t(s, autoMap[s]);
        });
      }
      var total = 0;
      Object.keys(hits).forEach(function(tgt) {
        if (hits[tgt] > 1) total += hits[tgt];
      });
      return total;
    }
    var vlanAutoDrops = new Set(
      (_lastJob && _lastJob.vlan_drops) || []
    );
    var userAutoDrops = new Set(
      (_lastJob && _lastJob.local_user_drops) || []
    );
    var vlanCollisions = countCollisions(
      _renameVlanUserMap,
      _lastJob && _lastJob.vlan_renames,
      vlanAutoDrops,
    );
    var userCollisions = countCollisions(
      _renameLocalUserMap,
      _lastJob && _lastJob.local_user_renames,
      userAutoDrops,
    );
    // SNMP communities — counted over EVERY source community, not
    // only the entries of the maps: renaming one onto the string of a
    // community nobody touched is a collision too, and the server
    // applies neither entry that makes one.
    var snmpAutoDrops = new Set(
      (_lastJob && _lastJob.snmp_community_drops) || []
    );
    var snmpApplied = _nameMap(_lastJob && _lastJob.snmp_community_renames);
    var snmpHits = Object.create(null);
    snmpSourceCommunities(_lastJob).forEach(function(src) {
      var userVal = _renameSnmpCommunityMap[src];
      if (userVal === null) return;
      if (userVal === undefined && snmpAutoDrops.has(src)) return;
      var effective = userVal !== undefined
        ? userVal
        : (snmpApplied[src] !== undefined ? snmpApplied[src] : src);
      snmpHits[effective] = (snmpHits[effective] || 0) + 1;
    });
    var snmpCollisions = 0;
    Object.keys(snmpHits).forEach(function(tgt) {
      if (snmpHits[tgt] > 1) snmpCollisions += snmpHits[tgt];
    });

    // SNMPv3 user totals — list-oriented, uses same counters as
    // local_users.  Server does first-wins merge on collision
    // (auth/priv keys never combined), so collisions here are
    // informational-only and don't feed the Apply-disable gate
    // (matching the local_users semantic).
    var snmpv3Overrides = 0, snmpv3Drops = 0;
    if (typeof _renameSnmpV3UserMap === 'object' && _renameSnmpV3UserMap) {
      Object.keys(_renameSnmpV3UserMap).forEach(function(k) {
        if (_renameSnmpV3UserMap[k] === null) snmpv3Drops += 1;
        else snmpv3Overrides += 1;
      });
    }
    var snmpv3Auto = (_lastJob && _lastJob.snmpv3_user_renames)
      ? Object.keys(_lastJob.snmpv3_user_renames).length : 0;

    // NTP / DNS / syslog / RADIUS server totals: entries of the operator's map.  Two
    // hosts made one are written once, by the server, and said in a
    // warning; they do not hold Apply.
    var serverCounts = {};
    [['ntp', _renameNtpServerMap], ['dns', _renameDnsServerMap],
     ['syslog', _renameSyslogServerMap], ['radius', _renameRadiusServerMap],
     ['snmp_trap_hosts', _renameTrapHostMap]].forEach(function(pair) {
      var c = { overrides: 0, drops: 0 };
      Object.keys(pair[1]).forEach(function(k) {
        if (pair[1][k] === null) c.drops += 1;
        else c.overrides += 1;
      });
      serverCounts[pair[0]] = c;
    });

    var html = auto + ' auto';
    if (overrides) html += ' / ' + overrides + ' override' + (overrides > 1 ? 's' : '');
    if (drops) html += ' / <span class="mig-rename-summary-drop">'
                      + drops + ' drop' + (drops > 1 ? 's' : '') + '</span>';
    if (warnings) html += ' / <span class="mig-rename-summary-warn">'
                        + warnings + ' ⚠</span>';
    if (collisions) html += ' / <span class="mig-rename-summary-collision">'
                          + collisions + ' collision' + (collisions > 1 ? 's' : '')
                          + '</span>';
    // VLAN-category sub-summary — only surfaces when something
    // VLAN-related is happening, so port-only sessions don't see
    // extra noise.
    if (vlanAuto || vlanOverrides || vlanDrops || vlanCollisions) {
      html += ' &middot; <span data-testid="migrate-rename-summary-vlans">'
        + 'VLAN: ' + vlanAuto + ' auto';
      if (vlanOverrides) html += ' / ' + vlanOverrides + ' override'
        + (vlanOverrides > 1 ? 's' : '');
      if (vlanDrops) html += ' / <span class="mig-rename-summary-drop">'
        + vlanDrops + ' drop' + (vlanDrops > 1 ? 's' : '') + '</span>';
      if (vlanCollisions) html += ' / <span class="mig-rename-summary-collision">'
        + vlanCollisions + ' collision'
        + (vlanCollisions > 1 ? 's' : '') + '</span>';
      html += '</span>';
    }
    // Local-users sub-summary — same gate-on-any-state pattern.
    if (userAuto || userOverrides || userDrops || userCollisions) {
      html += ' &middot; <span data-testid="migrate-rename-summary-local-users">'
        + 'Users: ' + userAuto + ' auto';
      if (userOverrides) html += ' / ' + userOverrides + ' override'
        + (userOverrides > 1 ? 's' : '');
      if (userDrops) html += ' / <span class="mig-rename-summary-drop">'
        + userDrops + ' drop' + (userDrops > 1 ? 's' : '') + '</span>';
      if (userCollisions) html += ' / <span class="mig-rename-summary-collision">'
        + userCollisions + ' collision'
        + (userCollisions > 1 ? 's' : '') + '</span>';
      html += '</span>';
    }
    // SNMP sub-summary — shows only when SNMP-related activity exists.
    // Uses "cleared" wording instead of "drop" because clearing the
    // community is less dramatic than dropping a user — it just omits
    // the SNMP stanza rather than removing an identity.
    if (snmpAuto || snmpOverrides || snmpDrops) {
      html += ' &middot; <span data-testid="migrate-rename-summary-snmp">'
        + 'SNMP: ' + snmpAuto + ' auto';
      if (snmpOverrides) html += ' / ' + snmpOverrides + ' override';
      if (snmpDrops) html += ' / <span class="mig-rename-summary-drop">'
        + snmpDrops + ' clear</span>';
      html += '</span>';
    }
    // SNMPv3 sub-summary — list-oriented, mirrors the Users sub-
    // summary shape.  Drops are full user removals (stanza vanishes
    // from render output).
    if (snmpv3Auto || snmpv3Overrides || snmpv3Drops) {
      html += ' &middot; <span data-testid="migrate-rename-summary-snmpv3">'
        + 'SNMPv3: ' + snmpv3Auto + ' auto';
      if (snmpv3Overrides) html += ' / ' + snmpv3Overrides + ' override'
        + (snmpv3Overrides > 1 ? 's' : '');
      if (snmpv3Drops) html += ' / <span class="mig-rename-summary-drop">'
        + snmpv3Drops + ' drop' + (snmpv3Drops > 1 ? 's' : '')
        + '</span>';
      html += '</span>';
    }
    // NTP / DNS / syslog / RADIUS / trap-host sub-summaries — only when the operator has an entry.
    [['ntp', 'NTP'], ['dns', 'DNS'], ['syslog', 'Syslog'], ['radius', 'RADIUS'],
     ['snmp_trap_hosts', 'Trap hosts']]
        .forEach(function(pair) {
      var c = serverCounts[pair[0]];
      if (!c.overrides && !c.drops) return;
      html += ' &middot; <span data-testid="migrate-rename-summary-'
        + pair[0].replace(/_/g, '-') + '">'
        + pair[1] + ': ' + c.overrides + ' override' + (c.overrides === 1 ? '' : 's');
      if (c.drops) html += ' / <span class="mig-rename-summary-drop">'
        + c.drops + ' drop' + (c.drops > 1 ? 's' : '') + '</span>';
      html += '</span>';
    });
    summ.innerHTML = html;

    // Disable Apply when collisions exist in ANY pane — feature
    // parity across categories.  Even though the server auto-merges
    // VLAN + user collisions (union-by-policy) and wouldn't produce
    // duplicate stanzas, silently shipping a merge is almost always
    // an operator confusion rather than intent.  Forcing the operator
    // to resolve or explicitly drop prevents accidental merges.
    //
    // One exception, for ports.  Two of the SERVER's own renames on
    // one target name are what declaring the two devices is for: the
    // pairing by position puts each port on a port of its own.  While
    // an Apply would ask for that pairing, only a collision an entry
    // of the operator's takes part in holds it -- the server
    // re-decides the rest, and reports any that survives.
    var pairWaiting = (typeof devicePairWaiting === 'function')
      && devicePairWaiting();
    var held = '';
    if (pairWaiting ? ownCollisions : collisions) {
      held = pairWaiting
        ? 'two of your own entries end on one target name ('
          + firstOwnShared + ')'
        : 'two rows end on one target name (' + firstShared
          + ') — give one another target, or drop it';
    } else if (vlanCollisions) {
      held = 'two VLANs end on one VLAN id — change one, or drop it';
    } else if (userCollisions) {
      held = 'two local users end on one name — change one, or drop it';
    } else if (snmpCollisions) {
      held = 'two SNMP communities end on one name';
    }
    _applyHeldReason = held;
    var applyBtn = document.getElementById('mig-rename-apply-btn');
    if (applyBtn) {
      applyBtn.disabled = _renameApplying || !!held;
      // A disabled button that does not say why is a dead end.
      applyBtn.title = held ? 'Apply is held: ' + held : '';
    }
    var applyWhy = document.getElementById('mig-rename-apply-why');
    if (applyWhy) {
      applyWhy.textContent = held ? 'Apply is held: ' + held + '.' : '';
      applyWhy.style.display = held ? '' : 'none';
    }

    // Fit-check banner is re-rendered whenever the summary is —
    // same inputs (job state + user overrides can change source
    // drops/keeps) and same triggering events (profile/model/module
    // change, modal open, apply complete).  Inlining this call here
    // means every summary call-site automatically refreshes the
    // banner without touching all 9 chains.
    renderFitCheck();

    // Per-pane fit-check banners (VLANs + local_users).  Same
    // summary-is-the-universal-chokepoint pattern as renderFitCheck
    // above — all profile/module change handlers + override-mutating
    // paths flow through here.
    if (typeof renderPerPaneFitCheck === 'function') {
      renderPerPaneFitCheck();
    }

    // localStorage ack persistence — strict super-set of every
    // override-mutating callsite, so wiring save here means
    // partials don't need persistence awareness.  Idempotent on
    // equal state; safe to call freely.
    if (typeof saveRenameAck === 'function') saveRenameAck();
  }
