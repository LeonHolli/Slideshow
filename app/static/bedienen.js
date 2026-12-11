const $ = id => document.getElementById(id);
let daten = null, gezeichnet = '', gewaehlt = [], offen = null, ziel = null, dateien = [], sendet = null;

// Namen kommen vom Nutzer: nur als Text einsetzen, nie als HTML
function el(art, eigenschaften = {}, ...kinder) {
  const e = document.createElement(art);
  for (const [k, w] of Object.entries(eigenschaften)) k.includes('-') ? e.setAttribute(k, w) : e[k] = w;
  e.append(...kinder.filter(k => k !== null));
  return e;
}

async function ruf(methode, url, inhalt) {
  let r;
  try {
    r = await fetch(url, { method: methode, ...(inhalt && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(inhalt) }) });
  } catch { throw new Error('Das NAS antwortet nicht.'); }
  const a = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof a.detail === 'string' ? a.detail : 'Das hat nicht geklappt. Bitte die Eingabe prüfen.');
  return a;
}

let meldungUhr;
function melde(text) {
  $('meldung').textContent = text;
  $('meldung').hidden = false;
  clearTimeout(meldungUhr);
  meldungUhr = setTimeout(() => $('meldung').hidden = true, 4000);
}
const tu = f => async (...a) => { try { await f(...a); } catch (x) { melde(x.message); } };

const zahl = (n, eins, viele) => `${n.toLocaleString('de')} ${n === 1 ? eins : viele}`;
function umfang(s) {
  const t = [];
  if (s.fotos || !s.videos) t.push(zahl(s.fotos, 'Bild', 'Bilder'));
  if (s.videos) t.push(zahl(s.videos, 'Video', 'Videos'));
  if (s.offen) t.push(`${s.offen.toLocaleString('de')} in Vorbereitung`);
  if (s.fehler) t.push(`${s.fehler.toLocaleString('de')} nicht lesbar`);
  return t.join(' · ');
}
const finde = id => daten.shows.find(s => s.id === id);

// ---------- Hauptseite ----------

async function lade() {
  daten = await ruf('GET', '/api/shows');
  gewaehlt = gewaehlt.filter(finde);
  zeichne();
}

function zeichne() {
  const bild = JSON.stringify([daten, gewaehlt]);
  if (bild === gezeichnet) return;
  gezeichnet = bild;
  const heute = finde(daten.heute), rotation = daten.auswahl.length > 1;
  $('lage').textContent = heute ? 'Läuft gerade auf dem Pi' : 'Auf dem Pi läuft nichts';
  $('titel').textContent = heute ? heute.name : 'Wähle eine Show aus';
  $('info').textContent = !heute ? 'Mit zwei oder mehr Shows startest du eine Rotation.'
    : umfang(heute) + (rotation ? ` · Rotation aus ${daten.auswahl.length} Shows, morgen: ${finde(daten.morgen).name}` : '');
  $('held').hidden = !heute?.gross;
  if (heute?.gross && $('held').getAttribute('src') !== heute.gross) $('held').src = heute.gross;
  if (document.activeElement !== $('intervall')) $('intervall').value = daten.intervall;

  const fokus = document.activeElement?.dataset?.fokus;
  $('shows').replaceChildren(...daten.shows.map(kachel));
  if (!daten.shows.length) $('shows').append(el('p', { className: 'nichts' }, 'Noch keine Shows. Lade oben rechts deine erste hoch.'));
  if (fokus) document.querySelector(`[data-fokus="${fokus}"]`)?.focus({ preventScroll: true });

  $('leiste').hidden = !gewaehlt.length;
  $('leiste-text').textContent = gewaehlt.length > 1 ? `${gewaehlt.length} Shows, jeden Tag eine andere` : gewaehlt.length ? finde(gewaehlt[0]).name : '';
  $('los').textContent = gewaehlt.length > 1 ? 'Rotation starten' : 'Auf dem Pi zeigen';
}

function kachel(s) {
  const stelle = gewaehlt.indexOf(s.id), an = stelle >= 0, rotation = daten.auswahl.length > 1;
  const marke = s.id === daten.heute ? 'Läuft' : !rotation ? '' : s.id === daten.morgen ? 'Morgen' : daten.auswahl.includes(s.id) ? 'Rotation' : '';
  const wahl = el('button', { className: 'wahl', 'aria-pressed': an, 'aria-label': `${s.name} auswählen`, 'data-fokus': `w${s.id}` },
    s.klein ? el('img', { src: s.klein, alt: '', loading: 'lazy' }) : el('span', { className: 'leer' }, s.offen ? 'Wird vorbereitet' : 'Leer'),
    el('span', { className: 'pruef' }, an ? (gewaehlt.length > 1 ? String(stelle + 1) : '✓') : ''),
    marke ? el('span', { className: 'marke' + (marke === 'Läuft' ? ' heute' : '') }, marke) : null);
  wahl.onclick = () => {
    if (!s.fotos && !s.videos) return melde('Diese Show ist leer.');
    gewaehlt = an ? gewaehlt.filter(x => x !== s.id) : [...gewaehlt, s.id];
    zeichne();
  };
  const auf = el('button', { className: 'auf', 'aria-label': `${s.name} öffnen`, 'data-fokus': `a${s.id}` }, 'Öffnen');
  auf.onclick = tu(() => oeffne(s.id));
  return el('article', { className: 'kachel' }, wahl,
    el('div', { className: 'unten' }, el('div', {}, el('h2', { title: s.name }, s.name), el('p', { className: 'z' }, umfang(s))), auf));
}

$('abbrechen').onclick = () => { gewaehlt = []; zeichne(); };
$('los').onclick = tu(async () => {
  const mehrere = gewaehlt.length > 1;
  await ruf('PUT', '/api/auswahl', { shows: gewaehlt });
  gewaehlt = [];
  await lade();
  scrollTo({ top: 0, behavior: 'smooth' });
  melde(mehrere ? 'Rotation gestartet' : 'Der Pi wechselt jetzt die Show');
});
$('intervall').onchange = tu(async () => {
  const n = Number($('intervall').value);
  if (!Number.isInteger(n) || n < 2 || n > 3600) { $('intervall').value = daten.intervall; throw new Error('Bitte 2 bis 3600 Sekunden eingeben.'); }
  await ruf('PUT', '/api/einstellungen', { intervall: n });
  daten.intervall = n;
  melde('Zeit pro Bild gespeichert');
});

// ---------- Eine Show ----------

async function oeffne(id) {
  offen = id;
  const s = finde(id);
  $('show-name').value = s.name;
  $('gemischt').checked = s.gemischt;
  $('bilder').replaceChildren();
  await ladeBilder();
  if (!$('show').open) $('show').showModal();
  $('show').scrollTop = 0;
}

async function ladeBilder() {
  const id = offen, liste = await ruf('GET', `/api/shows/${id}/medien`);
  if (id !== offen) return;
  $('show-info').textContent = umfang(finde(id));
  $('bilder').replaceChildren(...liste.map(bildkarte));
}

function bildkarte(m) {
  const karte = el('figure', { title: m.name });
  const zeige = klein => {
    const drehen = el('button', { className: 'drehen', 'aria-label': `${m.name} drehen`, title: 'Nach rechts drehen' }, '↻');
    drehen.onclick = tu(async () => {
      drehen.disabled = true;
      const a = await ruf('POST', `/api/medien/${m.id}/drehen`).finally(() => drehen.disabled = false);
      zeige(a.klein);
      if (a.status === 'fertig') karte.querySelector('.drehen').focus();
    });
    karte.replaceChildren(klein ? el('img', { src: klein, alt: m.name, loading: 'lazy' })
      : el('span', { className: 'leer z' }, m.status === 'fehler' ? 'Nicht lesbar' : 'Wird vorbereitet'));
    if (m.typ === 'video') karte.append(el('span', { className: 'art' }, 'Video'));
    if (klein) karte.append(drehen);
  };
  zeige(m.klein);
  return karte;
}

$('show-zu').onclick = () => $('show').close();
$('show').onclose = () => { offen = null; tu(lade)(); };
$('show-name').onkeydown = e => { if (e.key === 'Enter') e.target.blur(); };
$('show-name').onchange = tu(async () => {
  const id = offen, name = $('show-name').value.trim();
  if (!name) { $('show-name').value = finde(id).name; throw new Error('Der Name darf nicht leer sein.'); }
  await ruf('PATCH', `/api/shows/${id}`, { name });
  await lade();
  melde('Name gespeichert');
});
$('gemischt').onchange = tu(() => ruf('PATCH', `/api/shows/${offen}`, { gemischt: $('gemischt').checked }));
$('dazu').onclick = () => oeffneLaden(offen);
$('weg').onclick = () => {
  $('sicher-titel').textContent = `„${finde(offen).name}“ löschen?`;
  $('sicher-fehler').textContent = '';
  $('sicher').showModal();
  $('sicher-nein').focus();
};
$('sicher-nein').onclick = () => $('sicher').close();
$('sicher-ja').onclick = async () => {
  $('sicher-ja').disabled = true;
  try {
    await ruf('DELETE', `/api/shows/${offen}`);
    $('sicher').close();
    $('show').close();
    melde('Show gelöscht');
  } catch (x) { $('sicher-fehler').textContent = x.message; }
  $('sicher-ja').disabled = false;
};

// ---------- Hochladen ----------

function oeffneLaden(show = null, neue = []) {
  if ($('laden').open) return nimm(neue);
  ziel = show;
  $('laden-titel').textContent = show ? `Zu „${finde(show).name}“ hinzufügen` : 'Neue Show';
  $('name-feld').hidden = !!show;
  $('name').value = '';
  $('dateien').value = '';
  $('laden-fehler').textContent = '';
  $('fortschritt').hidden = true;
  nimm(neue);
  $('laden').showModal();
}

function nimm(liste) {
  if (sendet) return;
  dateien = [...liste];
  $('dateien-text').textContent = !dateien.length ? 'ZIP, Fotos oder Videos auswählen'
    : dateien.length === 1 ? dateien[0].name : `${dateien.length} Dateien ausgewählt`;
  const zip = dateien.find(d => /\.zip$/i.test(d.name));
  if (zip && !$('name').value) $('name').value = zip.name.replace(/\.zip$/i, '');
  $('laden-los').disabled = !dateien.length;
}

function sende(show, datei, fortschritt) {  // XMLHttpRequest, weil fetch keinen Fortschritt beim Senden meldet
  return new Promise((ja, nein) => {
    const x = sendet = new XMLHttpRequest();
    x.open('PUT', `/api/shows/${show}/dateien?name=${encodeURIComponent(datei.name)}`);
    x.upload.onprogress = e => fortschritt(e.loaded);
    x.onload = () => {
      if (x.status === 200) return ja();
      let text;
      try { text = JSON.parse(x.responseText).detail; } catch { /* keine lesbare Antwort */ }
      nein(new Error(typeof text === 'string' ? text : 'Hochladen fehlgeschlagen.'));
    };
    x.onerror = () => nein(new Error('Die Verbindung zum NAS ist abgebrochen.'));
    x.onabort = () => nein(new Error('Abgebrochen.'));
    x.send(datei);
  });
}

$('laden-los').onclick = async () => {
  const name = $('name').value.trim();
  if (!ziel && !name) { $('laden-fehler').textContent = 'Gib der Show einen Namen.'; return $('name').focus(); }
  $('laden-fehler').textContent = '';
  $('laden-los').disabled = true;
  $('fortschritt').hidden = false;
  const balken = $('fortschritt').querySelector('progress'), gesamt = dateien.reduce((n, d) => n + d.size, 0) || 1;
  const neu = !ziel, fehler = [];
  let show = ziel, fertig = 0, gut = 0;
  try {
    if (neu) show = (await ruf('POST', '/api/shows', { name })).id;
    for (const [i, d] of dateien.entries()) {
      try {
        await sende(show, d, n => {
          balken.value = (fertig + n) / gesamt;
          $('fortschritt-text').textContent = n >= d.size && /\.zip$/i.test(d.name) ? `${d.name} wird entpackt …`
            : `Datei ${i + 1} von ${dateien.length} · ${Math.floor(100 * Math.min(1, (fertig + n) / gesamt))} %`;
        });
        gut++;
      } catch (x) {
        fehler.push(`${d.name}: ${x.message}`);
        if (sendet.status === 0) break;  // abgebrochen oder Verbindung weg
      }
      fertig += d.size;
    }
    if (neu && !gut) await ruf('DELETE', `/api/shows/${show}`);  // keine leere Show zuruecklassen
  } catch (x) { fehler.push(x.message); }
  sendet = null;
  $('fortschritt').hidden = true;
  $('laden-los').disabled = false;
  await tu(lade)();
  if (gut && offen) await tu(ladeBilder)();
  if (!fehler.length) { $('laden').close(); return melde('Hochgeladen. Die Bilder werden jetzt vorbereitet.'); }
  $('laden-fehler').textContent = (gut ? `${gut} von ${dateien.length} hochgeladen. ` : '') + fehler.slice(0, 3).join(' ');
  if (neu && gut) { ziel = show; $('name-feld').hidden = true; }  // ein zweiter Versuch ergaenzt dieselbe Show
};
$('neu').onclick = () => oeffneLaden();
$('dateien').onchange = e => nimm(e.target.files);
$('laden-zu').onclick = () => sendet ? sendet.abort() : $('laden').close();
$('laden').oncancel = e => { if (sendet) e.preventDefault(); };
$('laden').querySelector('form').onsubmit = e => { e.preventDefault(); if (!$('laden-los').disabled) $('laden-los').click(); };
addEventListener('beforeunload', e => { if (sendet) e.preventDefault(); });

addEventListener('dragover', e => { e.preventDefault(); document.body.classList.add('zieht'); });
addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('zieht'); });
addEventListener('drop', e => {
  e.preventDefault();
  document.body.classList.remove('zieht');
  if (e.dataTransfer.files.length) oeffneLaden(offen, e.dataTransfer.files);
});

tu(lade)();
setInterval(() => { if (!document.hidden) lade().catch(() => {}); }, 5000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) lade().catch(() => {}); });
