'use strict';
/* Statistics page. Loaded before app.js; uses its helpers and filters only when called. */

const RAMP = ['#a8d5a2', '#75bd6e', '#4a9e4b', '#2a7a36', '#0e4d22'];   // one hue, light to dark: more = darker
const STATS = {level: 'n', metric: 'area', all: false};
const LEVELS = [['q', 'حسب القضاء'], ['n', 'حسب الناحية'], ['heat', 'خارطة تركز']];
const sum = (list, value) => list.reduce((s, x) => s + value(x), 0);
const cultivated = f => isCrop(f.p);              // after correction, or as detected (label.js)
const areaOf = list => dunum(sum(list.filter(cultivated), f => f.p.ha));
const METRIC = {
  area: ['المساحة المزروعة (دونم)', areaOf],
  count: ['عدد الحقول المزروعة', L => L.filter(f => isField(f.p)).length],
  out: ['المزروع خارج العقود (دونم)', L => areaOf(L.filter(f => !f.p.in))],
};
/* A pivot is "outside contracts" only when most of it is outside: the thin edge left over when a pivot
   is cut at its contract line is not another pivot. */
const pivotsOutside = L => new Set(L.filter(f => isField(f.p) && !f.p.in && ['pivot', 'sprinkler'].includes(irrOf(f.p)) && f.p.pin < 50)
  .map(f => f.p.run + '|' + f.p.g)).size;
const oncePerContract = list => {          // a contract crossing two analysed areas is counted once, by its larger part
  const best = new Map();
  for (const c of list) if (!best.has(c.p.id) || best.get(c.p.id).p.ha < c.p.ha) best.set(c.p.id, c);
  return [...best.values()];
};

/* ---------- the small map ---------- */
const K = Math.cos(33.5 * Math.PI / 180);          // Anbar's latitude: keeps shapes in proportion
const px = lon => lon * K, py = lat => -lat;
const rings = g => g.type === 'Polygon' ? g.coordinates : g.coordinates.flat();
const outline = g => rings(g).map(r => 'M' + r.map(([x, y]) => `${px(x).toFixed(4)},${py(y).toFixed(4)}`).join('L') + 'Z').join('');
function boxOf(features) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const f of features) for (const r of rings(f.geometry)) for (const [lon, lat] of r) {
    const x = px(lon), y = py(lat);
    if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
  }
  return [x0, y0, x1, y1];
}
function labelPoint(features) {             // centre of the largest ring
  let best = null, size = 0;
  for (const f of features) for (const r of rings(f.geometry)) {
    let a = 0, cx = 0, cy = 0;
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const k = px(r[j][0]) * py(r[i][1]) - px(r[i][0]) * py(r[j][1]);
      a += k; cx += (px(r[j][0]) + px(r[i][0])) * k; cy += (py(r[j][1]) + py(r[i][1])) * k;
    }
    if (Math.abs(a) > size) { size = Math.abs(a); best = [cx / (3 * a), cy / (3 * a)]; }
  }
  return best;
}

function statsMap(everywhere) {             // `everywhere` = fields passing the filters, whatever the place
  const level = STATS.level, value = METRIC[STATS.metric][1];
  const analysed = new Map(placesNow().map(p => [p.nahia, p]));
  const keyOf = level === 'q' ? f => f.p.q : f => f.p.n;
  const groups = new Map(placesNow().map(p => [level === 'q' ? p.qadaa : p.nahia, []]));
  for (const f of everywhere) if (groups.has(keyOf(f))) groups.get(keyOf(f)).push(f);
  const values = new Map([...groups].map(([k, l]) => [k, value(l)]));
  const max = Math.max(1, ...values.values());
  const colour = v => RAMP[Math.min(4, Math.floor(v / max * 4.999))];
  const nameOf = k => { const p = meta.places.find(x => (level === 'q' ? x.qadaa : x.nahia) === k); return level === 'q' ? p.qadaa_ar : p.nahia_ar; };
  const q = $('#f-qadaa').value, n = $('#f-nahia').value;

  const all = geo.nahiyas.features;
  let focus = all.filter(f => n ? f.properties.name === n : q ? f.properties.q === q : analysed.has(f.properties.name));
  if ((STATS.all && !q && !n) || !focus.length) focus = all;
  let [x0, y0, x1, y1] = boxOf(focus);
  const pad = Math.max(x1 - x0, y1 - y0) * .06;
  x0 -= pad; y0 -= pad; x1 += pad; y1 += pad;
  const u = Math.max((x1 - x0) / 900, (y1 - y0) / 420);        // about one screen pixel in map units

  let svg = `<svg id="smap" viewBox="${x0} ${y0} ${x1 - x0} ${y1 - y0}" role="img" aria-label="خارطة ${esc(METRIC[STATS.metric][0])}">
    <defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="scale(${u}) rotate(45)">
    <rect width="6" height="6" fill="#eceff1"/><line x1="0" y1="0" x2="0" y2="6" stroke="#b0bec5" stroke-width="2"/></pattern></defs>`;
  for (const f of all) {
    const p = f.properties, place = analysed.get(p.name), key = place && (level === 'q' ? place.qadaa : place.nahia);
    const fill = !place ? 'url(#hatch)' : level === 'heat' ? '#eef3ee' : colour(values.get(key));
    const chosen = place && level !== 'q' && n === p.name;
    const tip = !place ? `${p.ar}: ما محلل بعد` : level === 'heat' ? p.ar : `${level === 'q' ? 'قضاء ' + place.qadaa_ar : p.ar}: ${fmt(values.get(key))}`;
    svg += `<path ${place ? `data-r="${esc(key)}"` : ''} d="${outline(f.geometry)}" fill="${fill}" stroke="${chosen ? '#E65100' : level === 'q' && place ? fill : '#90a4ae'}"
      stroke-width="${chosen ? 2.5 : .8}" vector-effect="non-scaling-stroke"><title>${esc(tip)}</title></path>`;
  }
  if (level === 'q') for (const f of geo.qadaas.features) {
    const chosen = q === f.properties.name;
    svg += `<path d="${outline(f.geometry)}" fill="none" stroke="${chosen ? '#E65100' : '#546e7a'}" stroke-width="${chosen ? 2.5 : 1.2}" vector-effect="non-scaling-stroke" pointer-events="none"/>`;
  }
  if (level === 'heat') {
    const size = 8 * u, cells = new Map();
    for (const f of everywhere) {
      if (!inPlace(f.p.n)) continue;
      const v = STATS.metric === 'count' ? +isField(f.p) : !cultivated(f) || (STATS.metric === 'out' && f.p.in) ? 0 : f.p.ha;
      if (!v) continue;
      const key = Math.floor(px(f.centre.lng) / size) + ',' + Math.floor(py(f.centre.lat) / size);
      cells.set(key, (cells.get(key) || 0) + v);
    }
    const sorted = [...cells.values()].sort((a, b) => a - b);
    const steps = [.2, .4, .6, .8].map(s => sorted[Math.floor(s * sorted.length)]);
    for (const [key, v] of cells) {
      const [i, j] = key.split(',').map(Number);
      svg += `<rect x="${i * size}" y="${j * size}" width="${size * .9}" height="${size * .9}" rx="${size * .2}" fill="${RAMP[steps.filter(t => v > t).length]}" pointer-events="none"/>`;
    }
  } else {
    const placed = [];
    for (const [key] of [...values].sort((a, b) => b[1] - a[1])) {
      const at = labelPoint(all.filter(f => { const p = analysed.get(f.properties.name); return p && (level === 'q' ? p.qadaa : p.nahia) === key; }));
      if (!at) continue;
      const half = nameOf(key).length * 3.6 * u, tall = 9 * u;
      if (placed.some(([x, y, w]) => Math.abs(at[0] - x) < half + w && Math.abs(at[1] - y) < 2 * tall)) continue;
      placed.push([at[0], at[1], half]);
      svg += `<text x="${at[0]}" y="${at[1]}" text-anchor="middle" font-size="${12 * u}" font-weight="700" fill="#111" stroke="#fff" stroke-width="${3 * u}" paint-order="stroke" pointer-events="none">${esc(nameOf(key))}</text>`;
    }
  }
  svg += '</svg>';

  const rank = [...values].sort((a, b) => b[1] - a[1]).map(([k, v]) =>
    `<div data-r="${esc(k)}" class="${(level === 'q' ? q : n) === k ? 'sel' : ''}"><i style="width:${100 * v / max}%"></i><span>${level === 'q' ? 'قضاء ' : ''}${esc(nameOf(k))}</span><bdi>${fmt(v)}</bdi></div>`).join('');
  return `<div class="box full">
    <div class="row"><h3>وين تتركز الزراعة</h3><button data-act="map">أرني على الخارطة</button>
      <span class="seg">${LEVELS.map(([k, t]) => `<button data-level="${k}" class="${level === k ? 'on' : ''}">${t}</button>`).join('')}</span>
      <select id="metric" aria-label="المقياس">${Object.entries(METRIC).filter(([k]) => meta.has_contracts || k !== 'out').map(([k, m]) => `<option value="${k}" ${STATS.metric === k ? 'selected' : ''}>${m[0]}</option>`).join('')}</select>
      <button data-extent>${STATS.all ? 'المناطق المحللة' : 'كل الأنبار'}</button>
      <span class="note">أقل<span class="ramp">${RAMP.map(c => `<i style="background:${c}"></i>`).join('')}</span>أكثر. المخطط = ما محلل بعد.</span></div>
    <div class="mapcard">${svg}<div class="rank">${rank}<p class="note">اضغط منطقة حتى تصير الأرقام كلها عليها، واضغطها ثانية حتى ترجع.</p></div></div>
    <p class="note">الحدود الإدارية: OCHA COD-AB. ${level === 'q' ? 'القضاء ممكن يكون محلل بجزء منه بس.' : ''}</p></div>`;
}

/* ---------- charts ---------- */
function stacked(items) {                    // [label, value, colour]
  const total = sum(items, i => i[1]);
  if (!total) return '<p class="note">ما أكو شي بهذا الاختيار.</p>';
  return `<div class="bar">${items.filter(i => i[1]).map(i => `<i style="width:${100 * i[1] / total}%;background:${i[2]}" title="${i[0]}: ${fmt(i[1])}"></i>`).join('')}</div>
    <div class="leg">${items.map(i => `<em><i class="dot" style="background:${i[2]}"></i>${i[0]} <bdi>${fmt(i[1])} (${Math.round(100 * i[1] / total)}%)</bdi></em>`).join('')}</div>`;
}
function bars(items, filter, unit = 'حقل') {               // [label, dunum, fields, colour, value to filter by]
  const max = Math.max(1, ...items.map(i => i[1]));
  return items.map(i => `<div class="hrow" ${filter ? `data-set="${filter}" data-val="${i[4]}" title="اضغط حتى تفلتر"` : ''}>
    <span>${i[0]}</span><div><div style="width:${100 * i[1] / max}%;background:${i[3] || '#37474F'}"></div></div><bdi>${fmt(i[1])} دونم · ${fmt(i[2])} ${unit}</bdi></div>`).join('');
}

/* One box for each linked layer: the planted area of every irrigation project or sector, pressed to filter by it. */
function zoneBoxes() {
  const kinds = [['project', 'zp', 'حسب مشروع الري', '#6A1B9A'], ['sector', 'zs', 'حسب المقاطعة (الطبقة المربوطة)', '#AD1457']]
    .filter(([kind]) => (meta.zones || {})[kind]);
  if (!kinds.length) return '';
  const L = fields.filter(f => passes(f, {view: true, anyZone: true}));
  const C = oncePerContract(contracts.filter(c => passesContract(c, {view: true})));
  return `<div class="thirds">` + kinds.map(([kind, key, title, colour]) => {
    const items = meta.zones[kind].map(name => {
      const mine = L.filter(f => f.p[key] === name), of = C.filter(c => c.p[key] === name);
      const note = meta.has_contracts && of.length ? ` <small>(عقود مزروعة ${fmt(of.filter(c => c.p.st === 'planted').length)} / ${fmt(of.length)})</small>` : '';
      return [esc(name) + note, areaOf(mine), mine.filter(f => isField(f.p)).length, colour, esc(name)];
    }).sort((a, b) => b[1] - a[1]);
    return `<div class="box"><h3>${title}</h3>${bars(items, 'f-' + key)}<p class="note">القطعة تنحسب كاملة على ${kind === 'project' ? 'المشروع' : 'المقاطعة'} اللي مركزها داخله.</p></div>`;
  }).join('') + '</div>';
}

/* The standard size a pivot is closest to (dunum); none when it is far from all of them. */
function sizeClass(d) {
  const s = lists.pivot_sizes;
  return d < s[0] * .75 || d > s[s.length - 1] * 1.2 ? 0 : s.reduce((a, b) => Math.abs(b - d) < Math.abs(a - d) ? b : a);
}
/* Pivots by size. A drawn pivot has the size chosen for it; a detected one is put by its whole planted area. */
function pivotSizes(L) {
  const key = f => f.p.run + '|' + f.p.g, shown = new Set(L.filter(f => isCrop(f.p) && irrOf(f.p) === 'pivot').map(key)), all = new Map();
  for (const f of fields) if (shown.has(key(f)) && isCrop(f.p)) {
    const x = all.get(key(f)) || {ha: 0, pv: 0};
    x.ha += f.p.ha; x.pv = f.p.pv || x.pv; all.set(key(f), x);
  }
  const rows = new Map([...lists.pivot_sizes, 0].map(s => [s, [s ? `${s} دونم` : 'خارج القياس', 0, 0, s ? '#1565C0' : '#9E9E9E']]));
  for (const x of all.values()) if (x.pv || x.ha >= meta.min_field_ha) {
    const row = rows.get(x.pv || sizeClass(dunum(x.ha)));
    row[1] += dunum(x.ha); row[2]++;
  }
  return [...rows.values()].filter(r => r[2]);
}

/* Who made the platform: on the statistics page and on every printed sheet. */
const CREDIT = 'طُوّرت هذه المنصة ضمن مشروع <bdi>Improving Climate Resilience and Social Cohesion in Anbar (ICCA)</bdi>، '
  + 'المنفَّذ من قبل الوكالة الألمانية للتعاون الدولي <bdi>(GIZ)</bdi> بتكليف من الوزارة الاتحادية الألمانية للتعاون الاقتصادي والتنمية <bdi>(BMZ)</bdi>، '
  + 'بالتعاون مع ديوان محافظة الأنبار ومديرية الزراعة في الأنبار.';

/* ---------- the page ---------- */
function renderStats() {
  const page = $('#stats');
  if (!seasonRuns().length) {
    page.innerHTML = `<div class="box lone">ما أكو نتائج لهاي الفترة (${esc($('#season').selectedOptions[0].text)} ${esc($('#year').value)}). تظهر هنا بعد تشغيل CropMonitor لهاي الفترة وتحديث البيانات.</div>`;
    return;
  }
  const everywhere = fields.filter(f => passes(f, {anyPlace: true, view: true}));
  const L = everywhere.filter(f => inPlace(f.p.n) && inSection(f.p));
  const C = oncePerContract(contracts.filter(c => passesContract(c, {view: true})));
  const Call = oncePerContract(contracts.filter(c => passesContract(c, {anyPlace: true, view: true})));
  const planted = L.filter(f => isField(f.p));
  const total = areaOf(L), inContracts = areaOf(L.filter(f => f.p.in)), outside = total - inContracts;
  const edges = areaOf(L.filter(f => !f.p.in && f.p.pin >= 50));
  const review = planted.filter(f => certOf(f.p) === 'review').length;
  const done = L.filter(f => f.p.c === 'review' && f.p.f && decided(f.p)).length;
  const entered = L.filter(f => decided(f.p));
  const crops = [...lists.crops.map((c, i) => ['ANN:' + c, c, CROPC[i % 5]]),
    ...Object.entries(lists.classes).filter(([k]) => k !== 'ANN' && k !== 'UND').map(([k, t]) => [k, t, '#8D6E63'])]
    .map(([key, t, c]) => { const l = entered.filter(f => cropKey(f.p) === key); return [t, dunum(sum(l, f => f.p.ha)), l.length, c, key]; })
    .filter(x => x[2]);
  const kinds = lists.crops.filter(c => entered.some(f => cropKey(f.p) === 'ANN:' + c)).length;
  const state = s => C.filter(c => c.p.st === s).length;
  const early = isEarly($('#season').value), up = early ? 'emerged' : 'planted';          // early emergence has its own words
  const grown = early ? 'خضرة جديدة' : 'المزروع';
  const kpi = (icon, v, label, sub) => `<div class="box k"><svg class="i"><use href="#i-${icon}"/></svg><div><b><bdi dir="ltr">${v}</bdi></b><span>${label}</span>${sub ? `<small>${sub}</small>` : ''}</div></div>`;
  const irr = Object.entries(lists.irrigation).map(([key, t]) => [t, key, IRRC[key]]).map(([t, key, c]) => {
    const l = planted.filter(f => irrOf(f.p) === key);
    return [t, areaOf(l), l.length, c, key];
  });
  const far = [['أقل من 5 كم', d => d < 5000], ['من 5 إلى 20 كم', d => d >= 5000 && d <= 20000], ['أكثر من 20 كم', d => d > 20000]].map(([t, test]) => {
    const l = L.filter(f => test(f.p.d));
    return [t, areaOf(l), l.filter(f => isField(f.p)).length];
  });
  const rows = placesNow().map(place => {
    const l = everywhere.filter(f => f.p.n === place.nahia), c = Call.filter(x => x.p.n === place.nahia);
    return `<tr data-nahia="${esc(place.nahia)}" class="${$('#f-nahia').value === place.nahia ? 'sel' : ''}"><td>${esc(place.nahia_ar)}</td><td>${esc(place.qadaa_ar)}</td>
      <td>${fmt(areaOf(l))}</td><td class="contracts-only">${fmt(areaOf(l.filter(f => !f.p.in)))}</td><td class="contracts-only">${fmt(pivotsOutside(l))}</td>
      <td class="contracts-only"><bdi>${fmt(c.filter(x => x.p.st === up).length)} / ${fmt(c.length)}</bdi></td><td>${fmt(l.filter(f => isField(f.p) && certOf(f.p) === 'review').length)}</td></tr>`;
  }).join('');
  const dates = seasonRuns().map(r => [r.image_start, r.image_end]).flat().sort();
  const s = filterState(), fieldFilters = s.irr || s.k || s.cert || s.crop || s.in === 'in';

  const scroll = page.scrollTop;
  const noTaps = s.in === 'out' || s.in === 'mostly';                 // no contract is shown then
  page.innerHTML = `<div class="grid">
    ${early ? '' : '<div class="full row rbtn"><button type="button" class="on" data-act="report">🖨️ تقرير الموسم</button><span class="note">صفحتين للطباعة، للقضاء أو الناحية أو المقاطعة المختارة</span></div>'}
    <div class="kpis">
      ${kpi('leaf', fmt(total), early ? 'دونم خضرة جديدة' : 'دونم مزروع', `<bdi>${fmt(planted.length)}</bdi> حقل (1 هكتار فأكثر)`)}
      ${!meta.has_contracts ? '' : kpi('out', fmt(outside), early ? 'دونم خضرة جديدة خارج العقود' : 'دونم خارج العقود', `محاور ومرشات برا العقود: <bdi>${fmt(pivotsOutside(L))}</bdi>`
        + (edges >= 1 ? `<br>منها <bdi>${fmt(edges)}</bdi> دونم أطراف حقول أغلبها داخل عقد` : ''))}
      ${!meta.has_contracts ? '' : kpi('doc', noTaps ? '—' : `${fmt(state(up))} / ${fmt(C.length)}`, early ? 'عقود طلعت بيها خضرة من الكل' : 'عقود مزروعة من الكل')}
      ${kpi('search', fmt(review), 'حقل يحتاج مراجعة', done ? `<bdi>${fmt(done)}</bdi> تمت مراجعته` : '')}
    </div>
    ${statsMap(everywhere)}
    ${seasonBox()}
    ${meta.has_contracts ? pathBox(C) : ''}
    <div class="thirds">
      <div class="box contracts-only"><h3>داخل العقود وخارجها (دونم)</h3>${stacked([['داخل العقود', inContracts, '#008F75'], ['خارج العقود', outside, '#E65100']])}
        <h3 class="next">العقود حسب الحالة (عدد)</h3>${stacked(Object.entries(STATE).filter(([k]) => ['emerged', 'not_yet', 'green_before'].includes(k) === early).map(([k, v]) => [v[0], state(k), v[1]]))}
        ${fieldFilters ? '<p class="note">أرقام العقود تتأثر بالمكان والمقاطعة وحالة العقد بس.</p>' : ''}</div>
      <div class="box"><h3>حسب المحصول أو الصنف</h3>${crops.length ? bars(crops, 'f-crop') : `<p class="note">${corrected ? 'ما مصنّف أي حقل بعد. التصنيف من الخارطة بوضع «شغل».' : 'التصنيف اليدوي مطفي بهذا العرض.'}</p>`}
        ${crops.length ? `<p class="note">عدد المحاصيل: <bdi>${fmt(kinds)}</bdi>. من <bdi>${fmt(entered.length)}</bdi> حقل مصنّف يدوياً من <bdi>${fmt(planted.length)}</bdi>. مو عينة عشوائية.</p>` : ''}</div>
      <div class="box"><h3>حسب نوع الري</h3>${bars(irr, 'f-irr')}<p class="note">المحوري ينكشف من الشكل. الباقي من الإدخال.</p></div>
    </div>
    ${zoneBoxes()}
    <details class="details" ${STATS.details ? 'open' : ''}><summary>تفاصيل أكثر: أحجام المحاور، البعد عن الفرات، جدول النواحي</summary><div class="grid">
      <div class="box half"><h3>المحاور حسب الحجم</h3>${pivotSizes(L).length ? bars(pivotSizes(L), null, 'محور') : '<p class="note">ما أكو محاور بهذا الاختيار.</p>'}
        <p class="note">الحجم القياسي الأقرب لمساحة الخضرة بالمحور، فهو تقريبي. المحور المرسوم ياخذ الحجم اللي اخترته، ومساحته هنا الخضرة اللي داخله.</p></div>
      <div class="box half"><h3>البعد عن الفرات</h3>${bars(far)}<p class="note">البعد عن النهر قرينة بس، ما يثبت مصدر المي.</p>
        <h3 class="next">تقدم المراجعة (حقول)</h3>${stacked([['مراجَع', done, '#008F75'], ['باقي للمراجعة', review, '#B0BEC5']])}
        <h3 class="next">الأرقام</h3><span class="seg"><button data-corr="1" class="${corrected ? 'on' : ''}">بعد التصحيح</button><button data-corr="" class="${corrected ? '' : 'on'}">الآلية الأصلية</button></span></div>
      <div class="box full"><h3>حسب الناحية</h3><div class="wide"><table><thead><tr><th>الناحية</th><th>القضاء</th><th>${grown} (دونم)</th><th class="contracts-only">خارج العقود (دونم)</th>
        <th class="contracts-only">محاور ومرشات خارج العقود</th><th class="contracts-only">${early ? 'عقود طلعت بيها خضرة' : 'عقود مزروعة'}</th><th>تحتاج مراجعة</th></tr></thead><tbody>${rows}</tbody></table></div></div>
    </div></details>
    <p class="note full">تاريخ الصور: <bdi>${esc(dates[0])}</bdi> إلى <bdi>${esc(dates[dates.length - 1])}</bdi> (يختلف حسب المنطقة). تاريخ واحد بالذروة ما يفصل البساتين والنبت الطبيعي عن المحاصيل.
      «خارج العقود» يعني خارج طبقة العقود المتوفرة، وممكن تكون الطبقة ناقصة.</p>
    ${seasonRuns().some(r => r.partial) ? '<p class="note full"><b>انتباه:</b> بعض المناطق انحللت ببلوكات العقود بس، فأرقام «خارج العقود» والمزروع بيها أقل من الواقع.</p>' : ''}
    <p class="credit full">${CREDIT}</p></div>`;
  page.scrollTop = scroll;
}

/* ---------- clicks on the page ---------- */
function statsClick(e) {
  const t = e.target;
  if (t.dataset.corr !== undefined) { corrected = !!t.dataset.corr; return renderStats(); }
  if (t.dataset.level) { STATS.level = t.dataset.level; return renderStats(); }
  if ('extent' in t.dataset) { STATS.all = !STATS.all; return renderStats(); }
  if (t.dataset.act === 'map') return showOnMap();
  if (t.dataset.act === 'report') return openReport().catch(err => alert('ما انفتح التقرير: ' + err.message));
  if ('permcsv' in t.dataset) return permCsv();
  const sea = t.closest('[data-sea]');
  if (sea) {                      // the tile's season and pattern, then the map
    const [key, season] = sea.dataset.sea.split('|');
    if ($('#season').value !== season) { $('#season').value = season; $('#season').dispatchEvent(new Event('change')); }
    $('#f-sea').value = key; showOnMap();
    if (mode !== 'sea') { mode = 'sea'; hidden.clear(); legend(); render(); }
    return;
  }
  const path = t.closest('[data-path]');
  if (path) { REG.path = path.dataset.path; $('#reg').innerHTML = ''; return showPage('reg'); }
  const fold = t.closest('summary');
  if (fold) { STATS.details = !fold.parentElement.open; return; }       // kept when the page is drawn again
  const bar = t.closest('[data-set]'), row = t.closest('[data-nahia]'), region = t.closest('[data-r]');
  if (bar) { const select = $('#' + bar.dataset.set); select.value = select.value === bar.dataset.val ? '' : bar.dataset.val; return refresh(); }
  if (row) return choosePlace('nahia', row.dataset.nahia);
  if (region) return choosePlace(STATS.level === 'q' ? 'qadaa' : 'nahia', region.dataset.r);
}
