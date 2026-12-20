  /* ── NTP-, DNS-, syslog-, RADIUS-server and SNMP trap-host rename panes ─────
   * Sixth to tenth per-pane override categories.  One renderer for
   * all five: each pane lists the hosts of one list of the source
   * config (CanonicalIntent.ntp_servers / dns_servers /
   * syslog_servers, the host of each radius_servers record, and the
   * address of each snmp.trap_hosts record -- the job holds the host
   * and nothing else of a RADIUS server or a trap host, so no secret
   * reaches the page), one row per host, in
   * the config's order -- the order is the device's preference, so it
   * is not sorted.
   *
   * Map shape: _renameNtpServerMap / _renameDnsServerMap /
   *   _renameSyslogServerMap / _renameRadiusServerMap /
   *   _renameTrapHostMap = {source_host: target_host | null}
   *
   * The trap-host pane (category 'snmp_trap_hosts') differs in what
   * its server does, and the page follows it: an address is many
   * records (traps and informs, a community and a v3 user), so two
   * rows onto one address keep the records of both, and the marker
   * says so; addresses are compared in their canonical form
   * (_trapHostCanonical, as trap_host_names.canonical_address), so a
   * target that is its own source spelled otherwise is "keep" and is
   * not sent -- the server refuses a rename onto itself; a target
   * has to be an IPv4 or IPv6 address, which not every target takes a
   * host name for; and a host the config gives by a name is no row
   * (the job does not list it), and passes through untouched.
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
   *   _renameTrapHostMap    — {source_address: target_address | null}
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
    radius: Object.create(null), snmp_trap_hosts: Object.create(null),
  };

  /** The override map of *cat* ('ntp', 'dns', 'syslog', 'radius' or
   *  'snmp_trap_hosts'), read when asked: a reset gives each map anew. */
  function serverRenameMap(cat) {
    if (cat === 'ntp') return _renameNtpServerMap;
    if (cat === 'dns') return _renameDnsServerMap;
    if (cat === 'syslog') return _renameSyslogServerMap;
    if (cat === 'snmp_trap_hosts') return _renameTrapHostMap;
    return _renameRadiusServerMap;
  }

  /** How a pane names its rows in its heading. */
  var _SERVER_LABEL = {
    ntp: 'NTP server', dns: 'DNS server', syslog: 'syslog server', radius: 'RADIUS server',
    snmp_trap_hosts: 'SNMP trap host',
  };

  /** The job's fields of *cat*: its rows, what the last job renamed
   *  and what it dropped. */
  function serverJobField(cat, which) {
    if (cat === 'snmp_trap_hosts') {
      return { source: 'source_snmp_trap_hosts', renames: 'snmp_trap_host_renames',
               drops: 'snmp_trap_host_drops' }[which];
    }
    return { source: 'source_' + cat + '_servers', renames: cat + '_server_renames',
             drops: cat + '_server_drops' }[which];
  }

  /** The key of *cat* in its elements' ids and test ids
   *  ('snmp_trap_hosts' -> 'snmp-trap-hosts'), and the word of its
   *  rows' test ids. */
  function serverDomKey(cat) { return cat.replace(/_/g, '-'); }
  function serverRowWord(cat) { return cat === 'snmp_trap_hosts' ? 'host' : 'server'; }

  /** An address in the form two spellings of it share, as the server
   *  compares trap hosts (trap_host_names.canonical_address): an IPv4
   *  address with no leading zero, an IPv6 address group by group,
   *  anything else in lower case. */
  function _trapHostCanonical(text) {
    var v = String(text).trim();
    var four = _trapHostIPv4(v);
    if (four !== null) return four.join('.');
    var six = _trapHostIPv6(v);
    if (six !== null) return six;
    return v.toLowerCase();
  }

  /** The four numbers of an IPv4 address written with up to three
   *  digits a part, or null. */
  function _trapHostIPv4(v) {
    var parts = v.split('.');
    if (parts.length !== 4) return null;
    if (!parts.every(function(p) { return /^[0-9]{1,3}$/.test(p) && Number(p) <= 255; })) {
      return null;
    }
    return parts.map(function(p) { return Number(p); });
  }

  /** An IPv6 address as its eight groups in lower-case hexadecimal
   *  with no leading zero (an IPv4 address as its last two groups, a
   *  zone as written), or null when *v* is none. */
  function _trapHostIPv6(v) {
    if (v.indexOf(':') === -1) return null;
    var zone = '';
    var at = v.indexOf('%');
    if (at !== -1) {
      zone = v.slice(at);
      v = v.slice(0, at);
      if (zone.length < 2) return null;
    }
    var halves = v.toLowerCase().split('::');
    if (halves.length > 2) return null;
    var head = halves[0] ? halves[0].split(':') : [];
    var tail = (halves.length === 2 && halves[1]) ? halves[1].split(':') : [];
    var last = halves.length === 2 ? tail : head;
    if (last.length && last[last.length - 1].indexOf('.') !== -1) {
      // As Python's ipaddress reads one: no leading zero.
      if (!_TRAP_HOST_IPV4_RE.test(last[last.length - 1])) return null;
      var four = _trapHostIPv4(last[last.length - 1]);
      last.splice(last.length - 1, 1,
                  ((four[0] << 8) | four[1]).toString(16), ((four[2] << 8) | four[3]).toString(16));
    }
    var fill = halves.length === 2 ? 8 - head.length - tail.length : 0;
    if (halves.length === 2 && fill < 1) return null;
    var groups = head.slice();
    for (var i = 0; i < fill; i++) groups.push('0');
    groups = groups.concat(tail);
    if (groups.length !== 8) return null;
    if (!groups.every(function(g) { return /^[0-9a-f]{1,4}$/.test(g); })) return null;
    return groups.map(function(g) { return parseInt(g, 16).toString(16); }).join(':') + zone;
  }

  /** An IPv4 address with no leading zero, or an IPv6 address: what a
   *  trap host may be moved to (trap_host_names.is_trap_host_target).
   *  The server reads it again and answers in words for one it
   *  refuses. */
  var _TRAP_HOST_IPV4_RE = /^(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(?:\.(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$/;
  function serverTargetIsHost(cat, raw) {
    if (!_SERVER_HOST_RE.test(raw)) return false;
    if (cat !== 'snmp_trap_hosts') return true;
    return _TRAP_HOST_IPV4_RE.test(raw) || _trapHostIPv6(raw) !== null;
  }

  /** Whether *raw* is *src* itself, for the pane: a trap host by its
   *  canonical form, a server by its text. */
  function serverSameHost(cat, src, raw) {
    if (cat !== 'snmp_trap_hosts') return false;
    return _trapHostCanonical(src) === _trapHostCanonical(raw);
  }

  /** The source hosts of *cat* in *job*, each once, in the config's
   *  order. */
  function serverSourceHosts(job, cat) {
    var seen = Object.create(null);
    var hosts = [];
    ((job && job[serverJobField(cat, 'source')]) || []).forEach(function(h) {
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
  function renderTrapHostRenameTable() { renderServerRenameTable('snmp_trap_hosts'); }

  /** Build the rows of the *cat* pane from the job's source list, what
   *  the last job applied and the operator's map. */
  function renderServerRenameTable(cat) {
    var label = _SERVER_LABEL[cat];
    var dom = serverDomKey(cat);
    var word = serverRowWord(cat);
    var trap = (cat === 'snmp_trap_hosts');
    var rebuild = { ntp: renderNtpServerRenameTable, dns: renderDnsServerRenameTable,
                    syslog: renderSyslogServerRenameTable,
                    radius: renderRadiusServerRenameTable,
                    snmp_trap_hosts: renderTrapHostRenameTable }[cat];
    var sectionsEl = document.getElementById('mig-rename-' + dom + '-sections');
    var emptyEl = document.getElementById('mig-rename-' + dom + '-empty');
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
    var applied = _nameMap(_lastJob && _lastJob[serverJobField(cat, 'renames')]);
    var effective = serverEffectiveTargets(cat);
    // Hosts that more than one row ends on: one server, after Apply
    // (one address, for trap hosts: compared as the server compares).
    var hitKey = function(tgt) { return trap ? _trapHostCanonical(tgt) : tgt; };
    var hits = Object.create(null);
    sources.forEach(function(src) {
      var tgt = effective[src];
      if (tgt === null || tgt === undefined) return;
      var key = hitKey(tgt);
      if (!hits[key]) hits[key] = [];
      hits[key].push(src);
    });

    var table = document.createElement('table');
    table.className = 'mig-rename-table';
    table.setAttribute('data-testid', 'migrate-rename-' + dom + '-table');
    var thead = document.createElement('thead');
    thead.innerHTML = '<tr>'
      + '<th scope="col">Source ' + label + '</th>'
      + '<th scope="col">Applied</th>'
      + '<th scope="col">Override</th>'
      + '<th scope="col" style="width:1.5rem">⚠</th>'
      + '</tr>';
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    sources.forEach(function(src) {
      var tr = document.createElement('tr');
      tr.setAttribute('data-testid', 'migrate-rename-' + dom + '-' + word + '-row-' + src);
      var userVal = map[src];
      var isUserDropped = userVal === null;
      var isDropped = isUserDropped;
      var hasOverride = userVal !== undefined && !isUserDropped;
      var target = effective[src];
      var others = (target === null || target === undefined) ? [] : hits[hitKey(target)];
      var merged = !isDropped && others && others.length > 1;
      if (merged) tr.classList.add('has-collision');
      if (hasOverride) tr.classList.add('has-override');
      if (isDropped) tr.classList.add('has-drop');

      var appliedTarget = applied[src];
      var lastDropped = ((_lastJob && _lastJob[serverJobField(cat, 'drops')]) || []).indexOf(src) !== -1;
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
      inp.placeholder = trap
        ? 'IPv4 or IPv6 address (leave blank to keep)'
        : 'address or host name (leave blank to keep)';
      var refused = (!isUserDropped && refusedMap[src] !== undefined)
        ? refusedMap[src] : null;
      inp.value = isUserDropped
        ? ''
        : (refused !== null ? refused : (hasOverride ? userVal : ''));
      inp.disabled = isUserDropped;
      inp.setAttribute('data-testid', 'migrate-rename-' + dom + '-' + word + '-override-' + src);
      var markRefused = function(is) {
        if (is) {
          inp.setAttribute('aria-invalid', 'true');
          inp.title = (trap ? 'Not an IPv4 or IPv6 address' : 'Not an address or a host name')
            + ': nothing is sent for ' + src;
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
        if (!raw || serverSameHost(cat, src, raw)) {
          // Blank, or the trap host's own address spelled any way:
          // keep it as it is (the server refuses a rename onto itself).
          delete map[src];
          delete refusedMap[src];
        } else if (!serverTargetIsHost(cat, raw)) {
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
      dropLink.setAttribute('data-testid', 'migrate-rename-' + dom + '-' + word + '-drop-' + src);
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
        var with_ = others.filter(function(s) { return s !== src; }).join(', ');
        warnCell.innerHTML = '<span class="mig-rename-collision-icon" '
          + 'data-testid="migrate-rename-' + dom + '-' + word + '-merge-' + escapeHtml(src) + '" '
          + 'title="' + escapeHtml(trap
            ? 'One address with: ' + with_ + ' — every record of each is sent there; '
              + 'a record the same in every way is written once'
            : 'One server with: ' + with_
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
