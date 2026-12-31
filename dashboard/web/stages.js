/* The period is chosen by harvest season: the year, winter or summer, then the stage of the season.
   The page keeps its own two values (#year = the calendar year of the images, #season = the period code);
   the three controls here set them and follow them, so nothing else has to know about stages. */

/* which harvest season a period of a calendar year belongs to: December 2026 is part of winter 2027 */
function harvestOf(code, year) {
  if (code === 'winter' || code === 'summer') return {kind: code, harvest: year};
  const month = +code.slice(1);
  if (code[0] === 'm' && month >= 6 && month <= 9) return {kind: 'summer', harvest: year};
  return {kind: 'winter', harvest: month >= 10 ? year + 1 : year};
}

const runKeys = () => [...new Set(meta.runs.map(r => r.year + '|' + r.season))].map(k => { const [y, s] = k.split('|'); return {year: +y, code: s, ...harvestOf(s, +y)}; });

/* The stages of one season, latest first. The main ones are listed even when nothing was analysed for them,
   with the reason, so a person knows they exist and what to run. */
function stagesOf(kind, harvest) {
  const have = runKeys().filter(k => k.kind === kind && k.harvest === harvest);
  const used = new Set(), list = [];
  const add = (code, year, label, missing) => {
    const found = have.find(k => k.code === code && k.year === year);
    if (found) used.add(found);
    if (found || missing) list.push({code, year, label, ok: !!found, why: found ? '' : missing});
  };
  if (kind === 'summer') add('summer', harvest, `المحاصيل الصيفية: تموز ${harvest}`, 'ما محلل');
  else {
    const without = (month, year) => have.some(k => k.code === month && k.year === year) ? 'ينقص تشرين الثاني' : 'ما محلل';
    add('winter', harvest, `النهائي قبل الحصاد: نيسان ${harvest}`, 'ما محلل');
    add('e03', harvest, `وسط الموسم: طلوع آذار ${harvest}`, '');
    add('e02', harvest, `وسط الموسم: طلوع شباط ${harvest}`, list.some(s => s.code === 'e03') ? '' : without('m02', harvest));
    add('e01', harvest, `طلوع كانون الثاني ${harvest}`, '');
    add('e12', harvest - 1, `طلوع مبكر: كانون الأول ${harvest - 1}`, without('m12', harvest - 1));
  }
  for (const k of have.filter(k => !used.has(k)).sort((a, b) => b.year - a.year || periodMonth(b.code) - periodMonth(a.code)))
    list.push({code: k.code, year: k.year, label: `صور ${MONTHS[periodMonth(k.code) - 1]} ${k.year} (بدون مقارنة)`, ok: true, why: ''});
  return list;
}

const stageNow = () => harvestOf($('#season').value, +$('#year').value);

/* what the title of the page says about the chosen period */
function periodTitle() {
  const {kind, harvest} = stageNow(), code = $('#season').value;
  const season = `الموسم ${kind === 'winter' ? 'الشتوي' : 'الصيفي'} ${harvest}`;
  if (code === kind) return season;
  const stage = stagesOf(kind, harvest).find(s => s.code === code && String(s.year) === $('#year').value);
  return `${season}، ${stage ? stage.label.replace(' (بدون مقارنة)', '') : periodName(code)}`;
}

function syncStages() {
  const {kind, harvest} = stageNow(), all = runKeys();
  $('#syear').innerHTML = [...new Set(all.map(k => k.harvest))].sort((a, b) => b - a).map(y => `<option value="${y}">موسم ${y}</option>`).join('');
  $('#syear').value = harvest;
  $$('#skind button').forEach(b => { b.classList.toggle('on', b.dataset.k === kind); b.disabled = !all.some(k => k.kind === b.dataset.k && k.harvest === harvest); });
  const list = stagesOf(kind, harvest);
  $('#stage').innerHTML = list.map(s => `<option value="${s.year}|${s.code}"${s.ok ? '' : ' disabled'}>${esc(s.label)}${s.ok ? '' : ` (${s.why})`}</option>`).join('');
  $('#stage').value = `${$('#year').value}|${$('#season').value}`;
}

function showStage(year, code) {
  $('#year').value = String(year); periodChoices(); $('#season').value = code;
  $('#season').dispatchEvent(new Event('change'));
}

/* a season or a kind was picked: open its first stage that has data (April or July when it is there) */
function showSeason(harvest, kind) {
  const has = runKeys().filter(k => k.harvest === harvest);
  if (!has.length) return;
  if (!has.some(k => k.kind === kind)) kind = has[0].kind;
  const first = stagesOf(kind, harvest).find(s => s.ok);
  if (first) showStage(first.year, first.code);
}

function stageEvents() {
  $('#syear').addEventListener('change', e => showSeason(+e.target.value, stageNow().kind));
  $$('#skind button').forEach(b => b.addEventListener('click', () => showSeason(stageNow().harvest, b.dataset.k)));
  $('#stage').addEventListener('change', e => { const [y, code] = e.target.value.split('|'); showStage(y, code); });
}
