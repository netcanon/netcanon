  /* ── SNMP-community rename pane renderer ────────────────────────────
   * Fourth per-pane override category after ports + VLANs +
   * local_users.  One row per v1/v2c community of the source
   * (job.source_snmp_communities), in the tree's order: the first is
   * the one trap hosts are sent their traps with.  Same input +
   * drop-link widgets as the local-users pane.
   *
   * A row's test ids end in the community's POSITION, not its string:
   * the string is a shared secret, and a test id is an attribute any
   * script on the page reads.
   *
   * Map shape: _renameSnmpCommunityMap = {source_community: target | null}
   *   — the same shape as the server param snmp_community_rename_map.
   *   An entry that would give two communities one string is not
   *   applied by the server; the row says so before Apply.
   *
   * Extension point (future commit): trap_hosts is a list surface
   * and fits the same multi-row table pattern.  When adding it, drop
   * in a second sub-section below the community rows, render one row
   * per trap host, use a separate state map
   * _renameSnmpTrapHostMap = {src_host: tgt_host | null}.  The
   * server-side orchestrator already has a naming convention
   * (snmp_trap_host_rename_map) reserved on run_plan_with_overrides.
   *
   * Depends on module-scope state declared in migrate.html:
   *
   *   _lastJob                  — most recent server job response
   *   _renameSnmpCommunityMap   — {source_community: target_community | null}
   *
   * And module-scope helpers:
   *
   *   escapeHtml(s)
   *   renderRenamePreview()
   *   renderRenameSummary()
   *   renderRenameRailCounts()
   * ────────────────────────────────────────────────────────────────── */

  /** The source communities of *job*, in the tree's order.  A job made
   *  before the list existed names one community, or none. */
  function snmpSourceCommunities(job) {
    if (!job) return [];
    if (Array.isArray(job.source_snmp_communities)) {
      return job.source_snmp_communities.filter(function(c) {
        return typeof c === 'string' && c.length > 0;
      });
    }
    return job.source_snmp_community ? [job.source_snmp_community] : [];
  }

  /** Render the SNMP community-rename rows.  No-op + shows empty
   *  state when the source config declared no community. */
  function renderSnmpRenameTable() {
    var sectionsEl = document.getElementById('mig-rename-snmp-sections');
    var emptyEl = document.getElementById('mig-rename-snmp-empty');
    if (!sectionsEl) return;
    var focusKept = renameFocusUnder(sectionsEl);
    renameEmptyForRebuild(sectionsEl, renderSnmpRenameTable);

    var communities = snmpSourceCommunities(_lastJob);
    // Empty-state: no SNMP block parsed OR an SNMP block without a
    // community.  Either way the rename pane has nothing to target —
    // empty-state message, no table.
    if (!communities.length) {
      if (emptyEl) emptyEl.style.display = '';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';

    var appliedRenames = _nameMap(_lastJob && _lastJob.snmp_community_renames);
    var autoDroppedSet = new Set(
      (_lastJob && _lastJob.snmp_community_drops) || []
    );

    // Where each community would end, so that a row whose string two
    // communities would share can say the server will not apply it.
    function effectiveOf(src) {
      var userVal = _renameSnmpCommunityMap[src];
      if (userVal === null) return null;
      if (userVal === undefined && autoDroppedSet.has(src)) return null;
      if (userVal !== undefined) return userVal;
      return appliedRenames[src] !== undefined ? appliedRenames[src] : src;
    }
    var targetHits = Object.create(null);
    communities.forEach(function(src) {
      var effective = effectiveOf(src);
      if (!effective) return;
      targetHits[effective] = (targetHits[effective] || 0) + 1;
    });

    var table = document.createElement('table');
    table.className = 'mig-rename-table';
    table.setAttribute('data-testid', 'migrate-rename-snmp-table');
    var thead = document.createElement('thead');
    thead.innerHTML = '<tr>'
      + '<th scope="col">Source community</th>'
      + '<th scope="col">Auto target</th>'
      + '<th scope="col">Override</th>'
      + '<th scope="col" style="width:1.5rem">⚠</th>'
      + '</tr>';
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    communities.forEach(function(src, position) {
      var userVal = _renameSnmpCommunityMap[src];
      var isUserDropped = userVal === null;
      var isAutoDropped = userVal === undefined && autoDroppedSet.has(src);
      var isDropped = isUserDropped || isAutoDropped;
      var appliedTarget = appliedRenames[src];
      var hasOverride = userVal !== undefined && !isUserDropped;
      var effective = effectiveOf(src);
      var hasCollision = !isDropped && effective
        && targetHits[effective] > 1;

      var tr = document.createElement('tr');
      tr.setAttribute(
        'data-testid', 'migrate-rename-snmp-community-row-' + position,
      );
      if (hasCollision) tr.classList.add('has-collision');
      if (hasOverride) tr.classList.add('has-override');
      if (isDropped) tr.classList.add('has-drop');
      if (isAutoDropped) tr.classList.add('has-auto-drop');

      var autoCell;
      if (isAutoDropped) {
        autoCell = '<td class="mig-rename-no-auto">'
          + '(auto-cleared — not written)</td>';
      } else if (appliedTarget !== undefined && appliedTarget !== src) {
        autoCell = '<td>' + escapeHtml(appliedTarget) + '</td>';
      } else {
        autoCell = '<td class="mig-rename-no-auto">(no rewrite)</td>';
      }
      tr.innerHTML = '<td>' + escapeHtml(src) + '</td>' + autoCell;

      var overrideCell = document.createElement('td');
      overrideCell.className = 'mig-rename-target';
      var inp = document.createElement('input');
      inp.type = 'text';
      inp.placeholder = (appliedTarget !== undefined && appliedTarget !== src)
        ? ('auto: ' + appliedTarget)
        : 'new community (leave blank to keep)';
      inp.value = isDropped
        ? ''
        : ((userVal !== undefined && userVal !== null) ? userVal : '');
      inp.disabled = isDropped;
      inp.setAttribute('data-testid',
        'migrate-rename-snmp-community-override-' + position);
      // Typing changes the map, the preview and the counts.  The table
      // is rebuilt when the field is left, not on every key: a rebuild
      // replaces the field being typed in, which then held one
      // character and no focus -- ``private9`` typed was ``p``, and
      // ``p`` was the community Apply sent.
      inp.addEventListener('input', function() {
        var raw = inp.value.trim();
        if (!raw) {
          delete _renameSnmpCommunityMap[src];
        } else {
          _renameSnmpCommunityMap[src] = raw;
        }
        renderRenamePreview();
        renderRenameSummary();
        renderRenameRailCounts();
      });
      inp.addEventListener('change', function() {
        rebuildRenamePaneSoon(renderSnmpRenameTable);
      });
      overrideCell.appendChild(inp);

      // Drop / un-drop / keep-verbatim link — same three-state
      // machine as the ports + VLANs + local-users panes.  Clearing a
      // community leaves it out of the output.
      var dropLink = document.createElement('button');
      dropLink.type = 'button';
      dropLink.className = 'mig-rename-drop-link';
      if (isUserDropped) {
        dropLink.textContent = 'un-clear';
      } else if (isAutoDropped) {
        dropLink.textContent = 'keep verbatim';
      } else {
        dropLink.textContent = 'clear';
      }
      dropLink.setAttribute('data-testid',
        'migrate-rename-snmp-community-drop-' + position);
      dropLink.addEventListener('click', function() {
        if (isUserDropped) {
          delete _renameSnmpCommunityMap[src];
        } else if (isAutoDropped) {
          _renameSnmpCommunityMap[src] = src;
        } else {
          _renameSnmpCommunityMap[src] = null;
        }
        renderSnmpRenameTable();
        renderRenamePreview();
        renderRenameSummary();
        renderRenameRailCounts();
      });
      overrideCell.appendChild(dropLink);
      tr.appendChild(overrideCell);

      // Two communities with one string may differ in what they
      // allow, so the server applies neither entry that makes them.
      var warnCell = document.createElement('td');
      if (hasCollision) {
        warnCell.innerHTML = '<span class="mig-rename-collision-icon" '
          + 'title="' + escapeHtml(
            'Another community would have this string too — the server '
            + 'will not apply this rename'
          ) + '">⛔</span>';
      }
      tr.appendChild(warnCell);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    sectionsEl.appendChild(table);
    renameFocusBack(sectionsEl, focusKept);
  }
