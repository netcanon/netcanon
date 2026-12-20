  /* ── NTP-, DNS-, syslog- and RADIUS-server rename pane renderer ─────────────
   * Sixth to ninth per-pane override categories.  One renderer for
   * all four: each pane lists the hosts of one list of the source
   * config (CanonicalIntent.ntp_servers / dns_servers /
   * syslog_servers, and the host of each radius_servers record --
   * the job holds the host and nothing else of a RADIUS server, so
   * no secret reaches the page), one row per host, in
   * the config's order -- the order is the device's preference, so it
   * is not sorted.
   *
   * Map shape: _renameNtpServerMap / _renameDnsServerMap /
   *   _renameSyslogServerMap / _renameRadiusServerMap =
   *   {source_host: target_host | null}
   *
   * There is no automatic rewrite for a host: an address or a name is
   * the same on every platform.  The "Applied" column shows what the
   * last Apply did.  Two hosts renamed onto one become one server
   * where the first stood (the server says so in a warning); the row
   * is marked, and Apply is not held for it.
   *
   * A target that is no address or host name is not sent, and the
   * field goes on showing it, marked, as the VLAN pane does for an id
   * out of range.  The server checks more than the characters and
   * answers in words (422) for anything else it refuses.
   *
   * Depends on module-scope state declared in migrate.html:
   *
   *   _lastJob              — most recent server job response
   *   _renameNtpServerMap   — {source_host: target_host | null}
   *   _renameDnsServerMap   — {source_host: target_host | null}
   *   _renameSyslogServerMap — {source_host: target_host | null}
   *   _renameRadiusServerMap — {source_host: target_host | null}
   *
   * And module-scope helpers (defined in migrate.html):
   *
   *   escapeHtml(s), _nameMap(o)
   *   renderRenamePreview(), renderRenameSummary(),
   *   renderRenameRailCounts(), rebuildRenamePaneSoon(fn),
   *   renameFocusUnder(el), renameEmptyForRebuild(el, fn),
   *   renameFocusBack(el, kept)
   * ────────────────────────────────────────────────────────────────── */

  /** The characters a server's host may hold, and its length: what
   *  the server's own check allows before it reads the host. */
  var _SERVER_HOST_RE = /^[A-Za-z0-9.:%_-]{1,253}$/;

  /** What was typed for a host that is no host: nothing is sent for
   *  it.  By category, then source host. */
  var _renameServerRefused = {
    ntp: Object.create(null), dns: Object.create(null), syslog: Object.create(null),
    radius: Object.create(null),
  };

  /** The override map of *cat* ('ntp', 'dns', 'syslog' or 'radius'), read when
   *  asked: a reset gives each map anew. */
  function serverRenameMap(cat) {
    if (cat === 'ntp') return _renameNtpServerMap;
    if (cat === 'dns') return _renameDnsServerMap;
    if (cat === 'syslog') return _renameSyslogServerMap;
    return _renameRadiusServerMap;
  }

  /** How a pane names its servers in its heading. */
  var _SERVER_LABEL = { ntp: 'NTP', dns: 'DNS', syslog: 'syslog', radius: 'RADIUS' };

  /** The source hosts of *cat* in *job*, each once, in the config's
   *  order. */
  function serverSourceHosts(job, cat) {
    var seen = Object.create(null);
    var hosts = [];
    ((job && job['source_' + cat + '_servers']) || []).forEach(function(h) {
      if (seen[h]) return;
      seen[h] = true;
      hosts.push(h);
    });
    return hosts;
  }

  /** Where each source host of *cat* ends at the next Apply: its
   *  target, or null when it is dropped.  Read from the operator's map
   *  alone: a host has no automatic rewrite, so what the last job did
   *  came from a map that Apply sends again, or that was since
   *  cleared. */
  function serverEffectiveTargets(cat) {
    var map = serverRenameMap(cat);
    var out = Object.create(null);
    serverSourceHosts(_lastJob, cat).forEach(function(src) {
      out[src] = map[src] !== undefined ? map[src] : src;
    });
    return out;
  }

  function renderNtpServerRenameTable() { renderServerRenameTable('ntp'); }
  function renderDnsServerRenameTable() { renderServerRenameTable('dns'); }
  function renderSyslogServerRenameTable() { renderServerRenameTable('syslog'); }
  function renderRadiusServerRenameTable() { renderServerRenameTable('radius'); }

  /** Build the rows of the *cat* pane from the job's source list, what
   *  the last job applied and the operator's map. */
  function renderServerRenameTable(cat) {
    var label = _SERVER_LABEL[cat];
    var rebuild = { ntp: renderNtpServerRenameTable, dns: renderDnsServerRenameTable,
                    syslog: renderSyslogServerRenameTable,
                    radius: renderRadiusServerRenameTable }[cat];
    var sectionsEl = document.getElementById('mig-rename-' + cat + '-sections');
    var emptyEl = document.getElementById('mig-rename-' + cat + '-empty');
    if (!sectionsEl) return;
    var focusKept = renameFocusUnder(sectionsEl);
    renameEmptyForRebuild(sectionsEl, rebuild);

    var sources = serverSourceHosts(_lastJob, cat);
    if (!sources.length) {
      if (emptyEl) emptyEl.style.display = '';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';

    var map = serverRenameMap(cat);
    var refusedMap = _renameServerRefused[cat];
    var applied = _nameMap(_lastJob && _lastJob[cat + '_server_renames']);
    var effective = serverEffectiveTargets(cat);
    // Hosts that more than one row ends on: one server, after Apply.
    var hits = Object.create(null);
    sources.forEach(function(src) {
      var tgt = effective[src];
      if (tgt === null || tgt === undefined) return;
      if (!hits[tgt]) hits[tgt] = [];
      hits[tgt].push(src);
    });

    var table = document.createElement('table');
    table.className = 'mig-rename-table';
    table.setAttribute('data-testid', 'migrate-rename-' + cat + '-table');
    var thead = document.createElement('thead');
    thead.innerHTML = '<tr>'
      + '<th scope="col">Source ' + label + ' server</th>'
      + '<th scope="col">Applied</th>'
      + '<th scope="col">Override</th>'
      + '<th scope="col" style="width:1.5rem">⚠</th>'
      + '</tr>';
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    sources.forEach(function(src) {
      var tr = document.createElement('tr');
      tr.setAttribute('data-testid', 'migrate-rename-' + cat + '-server-row-' + src);
      var userVal = map[src];
      var isUserDropped = userVal === null;
      var isDropped = isUserDropped;
      var hasOverride = userVal !== undefined && !isUserDropped;
      var target = effective[src];
      var merged = !isDropped && hits[target] && hits[target].length > 1;
      if (merged) tr.classList.add('has-collision');
      if (hasOverride) tr.classList.add('has-override');
      if (isDropped) tr.classList.add('has-drop');

      var appliedTarget = applied[src];
      var lastDropped = ((_lastJob && _lastJob[cat + '_server_drops']) || []).indexOf(src) !== -1;
      var appliedCell;
      if (lastDropped) {
        appliedCell = '<td class="mig-rename-no-auto">(dropped)</td>';
      } else if (appliedTarget !== undefined && appliedTarget !== src) {
        appliedCell = '<td>' + escapeHtml(appliedTarget) + '</td>';
      } else {
        appliedCell = '<td class="mig-rename-no-auto">(as in the source)</td>';
      }
      tr.innerHTML = '<td>' + escapeHtml(src) + '</td>' + appliedCell;

      var overrideCell = document.createElement('td');
      overrideCell.className = 'mig-rename-target';
      var inp = document.createElement('input');
      inp.type = 'text';
      inp.placeholder = 'address or host name (leave blank to keep)';
      var refused = (!isUserDropped && refusedMap[src] !== undefined)
        ? refusedMap[src] : null;
      inp.value = isUserDropped
        ? ''
        : (refused !== null ? refused : (hasOverride ? userVal : ''));
      inp.disabled = isUserDropped;
      inp.setAttribute('data-testid', 'migrate-rename-' + cat + '-server-override-' + src);
      var markRefused = function(is) {
        if (is) {
          inp.setAttribute('aria-invalid', 'true');
          inp.title = 'Not an address or a host name: nothing is sent for ' + src;
        } else {
          inp.removeAttribute('aria-invalid');
          inp.title = '';
        }
      };
      markRefused(refused !== null);
      // Typing changes the map, the preview and the counts.  The table
      // is rebuilt when the field is left, not on every key.
      inp.addEventListener('input', function() {
        var raw = inp.value.trim();
        if (!raw) {
          delete map[src];
          delete refusedMap[src];
        } else if (!_SERVER_HOST_RE.test(raw)) {
          delete map[src];
          refusedMap[src] = raw;
        } else {
          map[src] = raw;
          delete refusedMap[src];
        }
        markRefused(refusedMap[src] !== undefined);
        renderRenamePreview();
        renderRenameSummary();
        renderRenameRailCounts();
      });
      inp.addEventListener('change', function() {
        rebuildRenamePaneSoon(rebuild);
      });
      overrideCell.appendChild(inp);

      var dropLink = document.createElement('button');
      dropLink.type = 'button';
      dropLink.className = 'mig-rename-drop-link';
      dropLink.textContent = isUserDropped ? 'un-drop' : 'drop';
      dropLink.setAttribute('data-testid', 'migrate-rename-' + cat + '-server-drop-' + src);
      dropLink.addEventListener('click', function() {
        delete refusedMap[src];
        if (isUserDropped) {
          delete map[src];
        } else {
          map[src] = null;
        }
        rebuild();
        renderRenamePreview();
        renderRenameSummary();
        renderRenameRailCounts();
      });
      overrideCell.appendChild(dropLink);
      tr.appendChild(overrideCell);

      var warnCell = document.createElement('td');
      if (merged) {
        warnCell.innerHTML = '<span class="mig-rename-collision-icon" '
          + 'data-testid="migrate-rename-' + cat + '-server-merge-' + escapeHtml(src) + '" '
          + 'title="' + escapeHtml(
            'One server with: '
            + hits[target].filter(function(s) { return s !== src; }).join(', ')
            + ' — written once, where the first of them stands'
            + (cat === 'radius'
               ? ', with the first one\'s shared secret and ports'
               : '')
          ) + '">⛔</span>';
      }
      tr.appendChild(warnCell);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    sectionsEl.appendChild(table);
    renameFocusBack(sectionsEl, focusKept);
  }
