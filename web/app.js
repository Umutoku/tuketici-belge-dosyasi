const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name=local-token]').content;
const ocrThreshold = Number(document.querySelector('meta[name=ocr-threshold]').content);
const types = ["Fiş", "Fatura", "Servis fişi", "Yazışma", "Ekran görüntüsü", "Diğer"];
const infos = new Map();
let dossier = {version: 1, title: $("title").value, documents: [], findings: [], differences: [], missing: []};
let approvedReview = null;
let editId = null;
let corner = null;
let sourceMethod = null;
let sourceReading = null;
let selectedRegion = null;
let perspectiveEditor = null;
let dewarpEditor = null;
let busy = false;
const coord = [...$("region").querySelectorAll("input")];
const perspectiveCoordinates = [...$("perspective-coordinates").querySelectorAll("input")];

function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}

function button(text, onClick) {
  const result = node("button", text, "quiet");
  result.type = "button";
  result.addEventListener("click", onClick);
  return result;
}

function link(text, id, page) {
  const result = node("a", text);
  result.href = sourceUrl(id) + (page ? "#page=" + page : "");
  result.target = "_blank";
  result.rel = "noopener noreferrer";
  return result;
}

function sourceUrl(id) {
  return "/source/" + token + "/" + encodeURIComponent(id);
}

function previewUrl(id, page) {
  return "/preview/" + token + "/" + encodeURIComponent(id) + "/" + page;
}

function notify(message, error = false) {
  $("feedback").textContent = message;
  $("feedback").classList.toggle("error", error);
  $("feedback").hidden = false;
  $("feedback").focus();
}

async function post(path, body, file = false, extraHeaders = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"X-Local-Token": token, "Content-Type": file ? "application/octet-stream" : "application/json",
      ...extraHeaders},
    body: file ? body : JSON.stringify(body)
  });
  if (!response.ok) throw Error((await response.json()).error);
  return response;
}

async function action(control, work) {
  if (busy) return;
  busy = true;
  control.disabled = true;
  try {
    await work();
  } catch (error) {
    notify(error.message || "Yerel işlem tamamlanamadı.", true);
  } finally {
    busy = false;
    control.disabled = control.id === "package" && (!$("confirmed").checked || !approvedReview);
  }
}

function current() {
  return {...dossier, title: $("title").value};
}

async function validated(next) {
  return (await (await post("/review", next)).json()).case;
}

function invalidate() {
  approvedReview = null;
  $("confirmed").checked = false;
  $("package").disabled = true;
  $("report").hidden = true;
  $("approval").hidden = true;
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const anchor = node("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function options(select, empty, values) {
  const previous = select.value;
  select.replaceChildren();
  if (empty !== null) select.add(new Option(empty, ""));
  for (const [key, label] of values) select.add(new Option(label, key));
  if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
}

function isImage(doc) {
  return doc && /\.(png|jpe?g)$/i.test(doc.name);
}

function isPdf(doc) {
  return doc && /\.pdf$/i.test(doc.name);
}

function selectedDocument() {
  return dossier.documents.find((doc) => doc.id === $("source").value);
}

function box(overlay, region) {
  const labels = ["left", "top", "width", "height"];
  labels.forEach((label, i) => {overlay.style[label] = region[i] * 100 + "%";});
  overlay.hidden = false;
}

function updateOverlay() {
  const values = coord.map((input) => input.valueAsNumber / 100);
  $("overlay").hidden = true;
  if (perspectiveEditor || dewarpEditor) return;
  if (values.every(Number.isFinite) && values[2] > 0 && values[3] > 0) box($("overlay"), values);
}

function setRegion(region) {
  selectedRegion = region || null;
  coord.forEach((input, index) => {input.value = region ? region[index] * 100 : "";});
  corner = null;
}

function readingText(reading, low, corrected = false) {
  const value = reading.value + (reading.field === "amount" ? " TL" : "");
  return "İlk OCR okuması · " + value + " · " + reading.confidence.toLocaleString("tr-TR") + "/100"
    + (low ? " · Düşük güven" : "") + (corrected ? " · Elle düzeltildi" : "");
}

function setOcr(method = null, reading = null) {
  sourceMethod = method;
  sourceReading = reading;
  const notice = $("ocr-reading");
  const low = !!reading && reading.confidence < ocrThreshold;
  notice.hidden = !reading;
  notice.classList.toggle("ocr-low", low);
  notice.textContent = reading ? readingText(reading, low)
    + " · Tarihi veya tutarı düzenlerken işaretli dayanak korunur." : "";
}

function perspectivePoints() {
  return Array.from({length: 4}, (_, i) => {
    const x = perspectiveCoordinates[i * 2].valueAsNumber / 100;
    const y = perspectiveCoordinates[i * 2 + 1].valueAsNumber / 100;
    return [x, y].every((n) => n >= 0 && n <= 1) ? [x, y] : null;
  });
}

function drawPerspectivePoints() {
  const layer = $("perspective-points");
  layer.hidden = !perspectiveEditor;
  layer.replaceChildren();
  if (!perspectiveEditor) return;
  const points = perspectivePoints();
  points.forEach((point, index) => {
    if (!point) return;
    const marker = node("span", String(index + 1));
    [marker.style.left, marker.style.top] = point.map((n) => n * 100 + "%");
    layer.append(marker);
  });
  const count = points.filter(Boolean).length;
  $("perspective-status").textContent = count + " / 4 köşe seçildi.";
}

function fillPerspectivePoints(points = []) {
  perspectiveCoordinates.forEach((input, i) => {
    input.value = points[Math.floor(i / 2)] ? points[Math.floor(i / 2)][i % 2] * 100 : "";
  });
  drawPerspectivePoints();
}

function syncPerspective() {
  const doc = selectedDocument();
  const info = doc && infos.get(doc.id);
  const pdf = isPdf(doc);
  const maxPage = Math.min(100, info?.page_count || 0);
  const supported = !!(info && (isImage(doc) || (pdf && maxPage)));
  const page = pdf ? $("page").valueAsNumber : 1;
  const validPage = !pdf || (Number.isInteger(page) && page >= 1 && page <= maxPage);
  if (!supported || perspectiveEditor?.id !== doc.id) perspectiveEditor = null;
  $("perspective-controls").hidden = !supported;
  $("perspective-form").hidden = !perspectiveEditor;
  $("perspective-open").setAttribute("aria-expanded", String(!!perspectiveEditor));
  $("perspective-page-field").hidden = !pdf;
  $("perspective-page").disabled = !pdf;
  $("perspective-page").required = !!pdf;
  $("perspective-page").max = maxPage;
  if (!perspectiveEditor) {
    drawPerspectivePoints();
    return;
  }
  const saved = doc.manual_perspective?.find((entry) => entry.page === page);
  $("perspective-apply").disabled = !validPage;
  $("perspective-remove").hidden = !saved;
  if (page !== perspectiveEditor.page) {
    perspectiveEditor.page = page;
    $("perspective-page").value = validPage && pdf ? page : "";
    fillPerspectivePoints(saved?.corners);
  }
}

async function savePerspective(control, remove = false) {
  if (!perspectiveEditor) return;
  const doc = selectedDocument();
  const page = perspectiveEditor.page;
  const entries = (doc.manual_perspective || []).filter((entry) => entry.page !== page);
  if (!remove) entries.push({page, corners: perspectivePoints()});
  await storeManual(control, doc, "/perspective", "manual_perspective", entries, 4,
    remove ? "Otomatik algılamaya dönüldü." : "Köşe seçimi kaydedildi. OCR adaylarını inceleyebilirsiniz.");
}

async function storeManual(control, doc, route, setting, entries, version, success) {
  await action(control, async () => {
    notify("Belge seçilen ayarla yerel olarak okunuyor…");
    const info = await (await post(route, {id: doc.id, [setting]: entries})).json();
    if (info[setting].length) {
      doc[setting] = info[setting];
      dossier.version = Math.max(version, dossier.version);
    } else {
      delete doc[setting];
    }
    infos.set(doc.id, info);
    perspectiveEditor = null;
    dewarpEditor = null;
    invalidate();
    viewSource();
    notify(success);
  });
}

function drawDewarpPoints() {
  const layer = $("dewarp-points");
  layer.hidden = !dewarpEditor;
  layer.replaceChildren();
  if (!dewarpEditor) return;
  const {lines, active} = dewarpEditor;
  lines.forEach((line, row) => line.forEach((point, index) => {
    if (point.some((n) => n === null)) return;
    const marker = node("span", (row + 1) + "." + (index + 1), row === active ? "current" : "");
    [marker.style.left, marker.style.top] = point.map((n) => n * 100 + "%");
    layer.append(marker);
  }));
  const count = lines[active].filter((point) => point.every((n) => n !== null)).length;
  $("dewarp-status").textContent = "Satır " + (active + 1) + " · " + count + " nokta";
  $("dewarp-add-line").disabled = lines.length >= 6;
  $("dewarp-delete-line").disabled = lines.length <= 1;
  $("dewarp-add-point").disabled = lines[active].length >= 10;
  $("dewarp-delete-point").disabled = !lines[active].length;
}

function renderDewarpFields() {
  const {lines, active} = dewarpEditor;
  $("dewarp-line").replaceChildren(...lines.map((_, i) => new Option("Satır " + (i + 1), i)));
  $("dewarp-line").value = active;
  const fields = $("dewarp-coordinates");
  fields.replaceChildren();
  lines[active].forEach((point, index) => {
    for (const [axis, offset] of [["X", 0], ["Y", 1]]) {
      const label = node("label", "Nokta " + (index + 1) + " " + axis + " (%)");
      const input = node("input");
      input.type = "number";
      input.min = 0;
      input.max = 100;
      input.step = "any";
      input.value = point[offset] === null ? "" : point[offset] * 100;
      input.addEventListener("input", () => {
        const n = input.valueAsNumber / 100;
        point[offset] = n >= 0 && n <= 1 ? n : null;
        drawDewarpPoints();
      });
      label.append(input);
      fields.append(label);
    }
  });
  drawDewarpPoints();
}

function syncDewarp() {
  const doc = selectedDocument();
  const info = doc && infos.get(doc.id);
  const pdf = isPdf(doc);
  const maxPage = Math.min(100, info?.page_count || 0);
  const supported = !!(info && (isImage(doc) || (pdf && maxPage)));
  const page = pdf ? $("page").valueAsNumber : 1;
  const valid = !pdf || (Number.isInteger(page) && page >= 1 && page <= maxPage);
  if (!supported || dewarpEditor?.id !== doc.id) dewarpEditor = null;
  $("dewarp-controls").hidden = !supported;
  $("dewarp-form").hidden = !dewarpEditor;
  $("dewarp-open").setAttribute("aria-expanded", String(!!dewarpEditor));
  $("dewarp-page-field").hidden = !pdf;
  $("dewarp-page").disabled = !pdf;
  $("dewarp-page").required = !!pdf;
  $("dewarp-page").max = maxPage;
  if (!dewarpEditor) {
    drawDewarpPoints();
    return;
  }
  const saved = doc.manual_dewarp?.find((entry) => entry.page === page);
  $("dewarp-apply").disabled = !valid;
  $("dewarp-remove").hidden = !saved;
  if (page !== dewarpEditor.page) {
    dewarpEditor.page = page;
    dewarpEditor.lines = saved ? structuredClone(saved.lines) : [[], []];
    dewarpEditor.active = 0;
    $("dewarp-page").value = valid && pdf ? page : "";
    renderDewarpFields();
  }
}

function saveDewarp(control, remove) {
  if (!dewarpEditor) return;
  const doc = selectedDocument();
  const {page, lines} = dewarpEditor;
  const entries = (doc.manual_dewarp || []).filter((entry) => entry.page !== page);
  if (!remove) entries.push({page, lines});
  return storeManual(control, doc, "/dewarp", "manual_dewarp", entries, 5,
    remove ? "Elle satır düzleştirmesi kaldırıldı." : "Satır kontrol noktaları kaydedildi. OCR adaylarını inceleyebilirsiniz.");
}

function showCombinedSettings() {
  const doc = selectedDocument();
  const pdf = isPdf(doc);
  const page = pdf ? $("page").valueAsNumber : 1;
  const info = doc && infos.get(doc.id);
  const hasCorners = doc?.manual_perspective?.some((entry) => entry.page === page);
  const hasLines = doc?.manual_dewarp?.some((entry) => entry.page === page);
  const comparison = info?.ocr_comparisons.find((entry) => entry.page === (pdf ? page : null));
  const automatic = comparison?.perspective_source === "automatic" && comparison.dewarp_source === "manual";
  const automaticLines = comparison?.perspective_source === "manual" && comparison.dewarp_source === "automatic";
  const fullyAutomatic = comparison?.perspective_source === "automatic" && comparison.dewarp_source === "automatic";
  const status = $("combined-settings");
  status.hidden = !(fullyAutomatic || automaticLines || (info && hasLines && (hasCorners || automatic)));
  if (fullyAutomatic) {
    status.textContent = "Bu sayfada otomatik bulunan köşeler ve otomatik satır düzleştirmesi birlikte denendi.";
  } else if (automaticLines) {
    status.textContent = "Bu sayfada elle seçilen köşeler ve otomatik satır düzleştirmesi birlikte denendi.";
  } else {
    status.textContent = automatic
      ? "Bu sayfada otomatik bulunan köşeler ve elle seçilen satır noktaları birlikte denendi."
      : "Bu sayfada kayıtlı köşeler ve satır noktaları birlikte kullanılıyor.";
  }
}

function showRaster() {
  const doc = selectedDocument();
  const info = doc && infos.get(doc.id);
  const page = $("page").valueAsNumber;
  showCombinedSettings();
  const pdfRegion = isPdf(doc) && (info?.ocr_pages.includes(page) || coord.some((input) => input.value));
  const allowed = !!(isImage(doc) || pdfRegion);
  $("region").hidden = !allowed;
  for (const input of coord) {
    input.required = !!isImage(doc);
    input.disabled = !allowed;
  }
  const manualPdf = !!((perspectiveEditor || dewarpEditor) && isPdf(doc) && Number.isInteger(page)
    && page >= 1 && page <= Math.min(100, info?.page_count || 0));
  $("image-frame").hidden = (!allowed && !manualPdf) || !info;
  if ((!allowed && !manualPdf) || !info) return;
  const img = $("source-image");
  const url = pdfRegion || manualPdf ? previewUrl(doc.id, page) : sourceUrl(doc.id);
  if (img.getAttribute("src") !== url) img.src = url;
  img.alt = (pdfRegion || manualPdf ? doc.name + " · Sayfa " + page : doc.name)
    + (dewarpEditor ? " · Metin satırlarına kontrol noktası eklenebilir." :
      (perspectiveEditor ? " · Perspektif için dört köşe seçilebilir." : " · İki köşeyle kaynak bölgesi seçilebilir."));
  $("raster-label").textContent = pdfRegion || manualPdf ? "Özgün PDF · sayfa " + page : "Özgün görsel";
  updateOverlay();
}

function candidateCard(candidate, variant) {
  const value = candidate.date || candidate.amount + " TL";
  const item = node("div", undefined, "candidate");
  const location = candidate.method === "ocr"
    ? (candidate.page ? "Sayfa " + candidate.page + " · " : "")
      + (variant || "OCR adayı") + " · okuma puanı " + candidate.confidence.toLocaleString("tr-TR") + "/100"
    : "Sayfa " + candidate.page + " · metin satırı " + candidate.line;
  const warning = candidate.low_confidence ? " · Düşük güven" : "";
  const source = candidate.region_engine
    ? " · Okuma RapidOCR · Kaynak kutusu " + (candidate.region_engine === "tesseract" ? "Tesseract" : "RapidOCR")
    : "";
  item.append(node("strong", value), node("p", location + source + warning, candidate.low_confidence ? "ocr-low" : "small"),
    node("blockquote", candidate.quote),
    button("Adayı kullan · " + value, () => {
      perspectiveEditor = null;
      dewarpEditor = null;
      $("date").value = candidate.date || "";
      $("amount").value = candidate.amount || "";
      $("page").value = candidate.page || "";
      $("line").value = candidate.line || "";
      $("quote").value = candidate.quote;
      const field = candidate.date ? "date" : "amount";
      const reading = candidate.method === "ocr" ?
        {field, value: candidate[field], quote: candidate.quote, confidence: candidate.confidence} : null;
      setOcr(candidate.method || null, reading);
      setRegion(candidate.region);
      updateSourcePage();
      $("event").focus();
    }));
  return item;
}

function showCandidates(info) {
  const comparisons = new Map(info.ocr_comparisons.map((entry) => [entry.page, entry]));
  const list = $("candidates");
  if (!info.candidates.length && !comparisons.size) return;
  list.append(node("h3", "Tarih ve tutar adayları"));
  if (info.candidates.some((candidate) => candidate.method === "ocr")) {
    list.append(node("p", "OCR adayını seçip okunan alanı özgün belgede kontrol edin.", "small"));
  }
  for (const candidate of info.candidates) {
    const comparison = candidate.method === "ocr" && comparisons.get(candidate.page ?? null);
    const variant = comparison ? (comparison.preferred === "processed" ? "Düzeltilmiş OCR" : "Ham OCR") : "";
    list.append(candidateCard(candidate, variant));
  }
  for (const comparison of comparisons.values()) {
    const alternate = comparison.preferred === "processed" ? "Ham OCR" : "Düzeltilmiş OCR";
    const location = comparison.page ? " · Sayfa " + comparison.page : "";
    const details = node("details");
    details.append(node("summary", alternate + " ile karşılaştır" + location));
    const adjustments = [];
    if (comparison.segmentation === "sparse") adjustments.push("Seyrek metin okuması");
    if (comparison.segmentation === "isolated") adjustments.push("Ayrı metin bölgeleri");
    if (comparison.rotation_degrees) {
      adjustments.push("Yön düzeltmesi " + comparison.rotation_degrees.toLocaleString("tr-TR") + "°");
    }
    if (comparison.perspective) adjustments.push("Perspektif düzeltmesi");
    if (comparison.dewarp) adjustments.push("Kıvrım düzleştirmesi");
    if (comparison.dewarp_source === "manual") adjustments.push("Elle seçilen satır noktaları");
    if (comparison.perspective_source === "manual") adjustments.push("Elle seçilen köşeler");
    if (comparison.perspective && comparison.dewarp_source === "automatic") {
      adjustments.push("Otomatik satır düzleştirmesi");
    }
    if (comparison.perspective_source === "automatic" && comparison.dewarp) {
      adjustments.push("Otomatik bulunan köşeler");
    }
    if (comparison.deskew_degrees) {
      adjustments.push("Eğim düzeltmesi " + comparison.deskew_degrees.toLocaleString("tr-TR") + "°");
    }
    if (comparison.contrast) adjustments.push("Kontrast düzeltmesi");
    details.append(node("p", adjustments.join(" · "), "small"));
    if (!comparison.alternate_candidates.length) {
      details.append(node("p", "Bu okumada tarih veya tutar adayı bulunamadı.", "small"));
    }
    for (const candidate of comparison.alternate_candidates) details.append(candidateCard(candidate, alternate));
    list.append(details);
  }
}

function viewSource() {
  const doc = selectedDocument();
  const info = doc && infos.get(doc.id);
  $("locator").hidden = !doc;
  $("pages").hidden = !!isImage(doc);
  $("page").required = !!doc && !isImage(doc);
  $("line").disabled = !doc || !!isImage(doc);
  $("page").disabled = !doc || !!isImage(doc);
  $("quote-tip").hidden = !!isImage(doc);
  $("source-view").replaceChildren();
  $("candidates").replaceChildren();
  syncPerspective();
  syncDewarp();
  showRaster();
  if (!doc) {
    $("source-view").append(node("p", "Bir dayanak belgesi seçin.", "small"));
    return;
  }
  $("source-view").append(node("h3", doc.name));
  if (!info) {
    $("source-view").append(node("p", "Özgün dosya eksik. Belgeler bölümünden yeniden ekleyebilirsiniz.", "warning"));
    return;
  }
  const original = link("Özgün belgeyi aç", doc.id, isPdf(doc) ?
    Number($("page").value) || 1 : undefined);
  original.id = "open-source";
  $("source-view").append(original);
  for (const warning of info.warnings) $("source-view").append(node("p", warning, "warning"));
  if (info.ocr_fallback === "rapidocr_unavailable") {
    $("source-view").append(node("p", "RapidOCR kullanılamadı. OCR, Tesseract ile sürdürüldü.", "small"));
  }
  if (doc.manual_perspective?.length) {
    $("source-view").append(node("p", "Bu belgede elle seçilen köşeler saklanıyor.", "small"));
  }
  if (doc.manual_dewarp?.length) {
    $("source-view").append(node("p", "Bu belgede elle seçilen satır kontrol noktaları saklanıyor.", "small"));
  }
  if (!info.candidates.length && !info.warnings.length) {
    $("source-view").append(node("p", "Tarih veya tutar adayı bulunamadı. Kaynağı açıp elle kaydedebilirsiniz.", "small"));
  }
  showCandidates(info);
}

function updateDocuments() {
  $("documents").replaceChildren();
  dossier.documents.forEach((doc, index) => {
    const row = node("div", undefined, "document-row");
    const text = node("div");
    text.append(node("strong", "Ek " + (index + 1) + " · " + doc.type + " · " + doc.name));
    if (doc.origin) text.append(node("p", doc.origin, "small"));
    const controls = node("div", undefined, "actions");
    if (!infos.has(doc.id)) {
      text.append(node("p", "Özgün dosya eksik.", "warning"));
      const picker = node("input");
      picker.type = "file";
      picker.accept = ".pdf,.png,.jpg,.jpeg,.txt";
      picker.hidden = true;
      picker.addEventListener("change", () => action($("file"), async () => {
        const file = picker.files[0];
        if (!file) return;
        if (file.name !== doc.name) throw Error("Beklenen dosya adı " + doc.name + ".");
        await upload(doc, file);
        refresh();
        notify("Özgün dosya eklendi.");
      }));
      controls.append(picker, button("Özgün dosyayı ekle", () => picker.click()));
    }
    controls.append(button("Kaynağı aç", () => {
      $("source").value = doc.id;
      changeSource();
      $("source-heading").scrollIntoView({block: "nearest"});
    }), button("Düzenle", () => {
      const selection = node("select");
      options(selection, null, types.map((type) => [type, type]));
      selection.value = doc.type;
      selection.setAttribute("aria-label", "Belge türü");
      const origin = node("input");
      origin.value = doc.origin || "";
      origin.maxLength = 500;
      origin.setAttribute("aria-label", "Belgenin kökeni");
      origin.placeholder = "Belgenin kökeni";
      text.append(selection, origin);
      const save = button("Belge bilgisini kaydet", () => action(save, async () => {
        const documents = dossier.documents.map((item) => item.id === doc.id ?
          {...item, type: selection.value, origin: origin.value} : item);
        dossier = await validated({...current(), documents});
        refresh();
      }));
      controls.replaceChildren(save, button("Vazgeç", updateDocuments));
      selection.focus();
    }), button("Kaldır", () => action($("file"), async () => {
      if (dossier.findings.some((row) => row.source.document === doc.id)) {
        throw Error("Bu belge bir kaydın dayanağı. Önce o kaydı düzenleyin veya kaldırın.");
      }
      await post("/remove", doc.id);
      dossier.documents = dossier.documents.filter((item) => item.id !== doc.id);
      infos.delete(doc.id);
      refresh();
    })));
    row.append(text, controls);
    $("documents").append(row);
  });
}

function resetFinding() {
  editId = null;
  $("finding-form").reset();
  $("source").value = "";
  $("add-finding").textContent = "Kaydı ekle";
  $("cancel-finding").hidden = true;
  changeSource();
}

function editFinding(row) {
  perspectiveEditor = null;
  dewarpEditor = null;
  editId = row.id;
  const source = row.source;
  for (const field of ["event", "date", "amount", "note"]) $(field).value = row[field] || "";
  $("source").value = source.document || "";
  for (const field of ["page", "line", "quote"]) $(field).value = source[field] || "";
  setOcr(source.method || null, source.ocr || null);
  setRegion(source.region);
  viewSource();
  $("add-finding").textContent = "Değişikliği kaydet";
  $("cancel-finding").hidden = false;
  $("event").focus();
}

function refresh() {
  invalidate();
  updateDocuments();
  options($("source"), "Kullanıcı beyanı", dossier.documents.map((doc, i) =>
    [doc.id, "Ek " + (i + 1) + " · " + doc.name]));
  $("events").replaceChildren(...[...new Set(dossier.findings.map((row) => row.event))]
    .map((value) => new Option(value, value)));
  const values = dossier.findings.map((row) => [row.id,
    row.event + " · " + (row.amount !== undefined ? row.amount + " TL" : "Tutar eksik")]);
  options($("left"), "Kayıt seçin", values);
  options($("right"), "Kayıt seçin", values);
  $("findings").replaceChildren(...dossier.findings.map((row) => {
    const item = node("li");
    const summary = [row.event, row.date, row.amount === undefined ? "" : row.amount + " TL"].filter(Boolean);
    const doc = dossier.documents.find((d) => d.id === row.source.document);
    item.append(node("strong", summary.join(" · ")),
      node("p", doc ? doc.type + " · " + doc.name : "Kullanıcı beyanı", "small"));
    const reading = row.source.ocr;
    if (reading && reading.confidence < ocrThreshold) {
      item.append(node("p", readingText(reading, true, row[reading.field] !== reading.value), "ocr-low"));
    }
    const actions = node("div", undefined, "actions");
    actions.append(button("Düzenle", () => editFinding(row)), button("Kaldır", () => {
      if (dossier.differences.some((difference) => [difference.left, difference.right].includes(row.id))) {
        notify("Bu kayıt bir fark hesabında kullanılıyor. Önce o hesabı kaldırın.", true);
        return;
      }
      dossier.findings = dossier.findings.filter((item) => item.id !== row.id);
      if (editId === row.id) resetFinding();
      refresh();
    }));
    item.append(actions);
    return item;
  }));
  for (const [id, list] of [["differences", "differences"], ["missing-list", "missing"]]) {
    $(id).replaceChildren(...dossier[list].map((row, index) => {
      const item = node("li");
      const actions = node("div", undefined, "actions");
      actions.append(button("Kaldır", () => {
        dossier[list].splice(index, 1);
        refresh();
      }));
      item.append(node("strong", row.label || row), actions);
      return item;
    }));
  }
  viewSource();
}

async function upload(doc, file) {
  notify("Belge yerel olarak okunuyor…");
  const query = new URLSearchParams({id: doc.id, name: doc.name, sha256: doc.sha256 || ""});
  const headers = {};
  if (doc.manual_perspective) headers["X-Manual-Perspective"] = JSON.stringify(doc.manual_perspective);
  if (doc.manual_dewarp) headers["X-Manual-Dewarp"] = JSON.stringify(doc.manual_dewarp);
  const info = await (await post("/upload?" + query, file, true, headers)).json();
  doc.sha256 = info.sha256;
  infos.set(doc.id, info);
}

function changeSource() {
  perspectiveEditor = null;
  dewarpEditor = null;
  $("page").value = selectedDocument() && !isImage(selectedDocument()) ? "1" : "";
  $("line").value = "";
  $("quote").value = "";
  setOcr();
  setRegion();
  viewSource();
}

function updateSourcePage() {
  const doc = selectedDocument();
  if (isPdf(doc) && $("open-source")) {
    $("open-source").href = sourceUrl(doc.id) + "#page=" + (Number($("page").value) || 1);
  }
  syncPerspective();
  syncDewarp();
  showRaster();
}

function sourceDetails(source, annexes) {
  const element = node("div");
  const annex = annexes.get(source.document);
  element.append(annex?.available ? link(source.label, annex.id, source.page) : node("span", source.label));
  if (source.quote) element.append(node("blockquote", source.quote));
  if (source.ocr) {
    const reading = source.ocr;
    element.append(node("p", readingText(reading, reading.low_confidence, reading.corrected),
      reading.low_confidence ? "ocr-low" : "small"));
    if (reading.quote !== source.quote) element.append(node("blockquote", reading.quote));
  }
  if (source.status) element.append(node("p", source.status, "warning"));
  if (source.region && annex?.available) {
    const frame = node("div", undefined, "image-frame");
    const image = node("img");
    image.src = isPdf(annex) ? previewUrl(annex.id, source.page) : sourceUrl(annex.id);
    image.alt = source.label;
    const overlay = node("span");
    overlay.setAttribute("aria-hidden", "true");
    box(overlay, source.region);
    frame.append(image, overlay);
    element.append(frame);
  }
  return element;
}

function showReport(report) {
  const view = $("report");
  view.replaceChildren(node("h3", "Kronoloji"));
  const annexes = new Map(report.annexes.map((annex) => [annex.id, annex]));
  if (!report.chronology.length) view.append(node("p", "Olay kaydı yok."));
  for (const group of report.chronology) {
    const item = node("article");
    item.append(node("h4", group.event));
    if (group.conflict) item.append(node("p", "Tarih çelişkisi", "warning"));
    for (const row of group.findings) {
      const finding = node("div", undefined, "finding");
      const amount = row.amount === undefined ? "" : " · " + row.amount + " TL";
      finding.append(node("strong", (row.date || "Tarih belirtilmedi") + amount));
      if (row.note) finding.append(node("p", row.note));
      finding.append(sourceDetails(row.source, annexes));
      item.append(finding);
    }
    view.append(item);
  }
  if (report.differences.length) view.append(node("h3", "Tutar farkları"));
  for (const calc of report.differences) {
    const item = node("article");
    item.append(node("h4", calc.label), node("strong", calc.value === null ? "Girdi eksik" :
      calc.left.amount + " TL − (" + calc.right.amount + " TL) = " + calc.value + " TL"),
      node("p", "Eksilen · " + calc.left.event), sourceDetails(calc.left.source, annexes),
      node("p", "Çıkarılan · " + calc.right.event), sourceDetails(calc.right.source, annexes));
    view.append(item);
  }
  view.append(node("h3", "Eksik veya kontrol edilecek girdiler"));
  if (report.warnings.length) {
    const list = node("ul");
    list.append(...report.warnings.map((warning) => node("li", warning, "warning")));
    view.append(list);
  } else view.append(node("p", "Kayıt yok."));
  view.append(node("h3", "Numaralı ekler"));
  const list = node("ol");
  for (const annex of report.annexes) {
    const row = node("li");
    const text = annex.type + " · " + annex.name;
    row.append(annex.available ? link(text, annex.id) : node("span", text),
      node("p", annex.status, annex.available ? "small" : "warning"));
    if (annex.origin) row.append(node("p", annex.origin, "small"));
    row.value = annex.number;
    list.append(row);
  }
  view.append(list);
  if (!report.annexes.length) view.append(node("p", "Ek kaydı yok."));
  view.hidden = false;
  $("approval").hidden = false;
}

$("title").addEventListener("input", invalidate);
$("source").addEventListener("change", changeSource);
$("page").addEventListener("input", () => {
  setOcr();
  setRegion();
  $("line").value = "";
  $("quote").value = "";
  updateSourcePage();
});
$("cancel-finding").addEventListener("click", resetFinding);
$("import-button").addEventListener("click", () => $("import").click());
$("perspective-open").addEventListener("click", () => {
  const doc = selectedDocument();
  dewarpEditor = null;
  syncDewarp();
  if (perspectiveEditor) {
    perspectiveEditor = null;
    syncPerspective();
    showRaster();
    return;
  }
  perspectiveEditor = {id: doc.id, page: null};
  corner = null;
  if (isPdf(doc) && (!Number.isInteger($("page").valueAsNumber)
      || $("page").valueAsNumber < 1 || $("page").valueAsNumber > Math.min(100, infos.get(doc.id).page_count))) {
    $("page").value = "1";
    $("page").dispatchEvent(new Event("input"));
  } else {
    syncPerspective();
    showRaster();
  }
});
$("perspective-page").addEventListener("change", (event) => {
  if (!event.target.reportValidity()) return;
  $("page").value = event.target.value;
  $("page").dispatchEvent(new Event("input"));
});
$("perspective-form").addEventListener("submit", (event) => {
  event.preventDefault();
  savePerspective(event.submitter);
});
$("perspective-close").addEventListener("click", () => {
  perspectiveEditor = null;
  syncPerspective();
  showRaster();
  $("perspective-open").focus();
});
$("perspective-clear").addEventListener("click", () => fillPerspectivePoints());
$("perspective-remove").addEventListener("click", (event) => savePerspective(event.currentTarget, true));
for (const input of perspectiveCoordinates) input.addEventListener("input", drawPerspectivePoints);
$("dewarp-open").addEventListener("click", () => {
  const doc = selectedDocument();
  if (dewarpEditor) {
    dewarpEditor = null;
    updateSourcePage();
    return;
  }
  perspectiveEditor = null;
  dewarpEditor = {id: doc.id, page: null};
  $("dewarp-keyboard").open = false;
  corner = null;
  if (isPdf(doc) && (!Number.isInteger($("page").valueAsNumber)
      || $("page").valueAsNumber < 1 || $("page").valueAsNumber > Math.min(100, infos.get(doc.id).page_count))) {
    $("page").value = "1";
    $("page").dispatchEvent(new Event("input"));
  } else {
    updateSourcePage();
  }
});
$("dewarp-page").addEventListener("change", (event) => {
  if (!event.target.reportValidity()) return;
  $("page").value = event.target.value;
  $("page").dispatchEvent(new Event("input"));
});
$("dewarp-line").addEventListener("change", (event) => {
  dewarpEditor.active = Number(event.target.value);
  renderDewarpFields();
});
$("dewarp-add-line").addEventListener("click", () => {
  dewarpEditor.lines.push([]);
  dewarpEditor.active = dewarpEditor.lines.length - 1;
  renderDewarpFields();
});
$("dewarp-delete-line").addEventListener("click", () => {
  dewarpEditor.lines.splice(dewarpEditor.active, 1);
  dewarpEditor.active = Math.min(dewarpEditor.active, dewarpEditor.lines.length - 1);
  renderDewarpFields();
});
$("dewarp-add-point").addEventListener("click", () => {
  dewarpEditor.lines[dewarpEditor.active].push([null, null]);
  $("dewarp-keyboard").open = true;
  renderDewarpFields();
  const inputs = $("dewarp-coordinates").querySelectorAll("input");
  inputs[inputs.length - 2].focus();
});
$("dewarp-delete-point").addEventListener("click", () => {
  dewarpEditor.lines[dewarpEditor.active].pop();
  renderDewarpFields();
});
$("dewarp-form").addEventListener("submit", (event) => {
  event.preventDefault();
  saveDewarp(event.submitter, false);
});
$("dewarp-remove").addEventListener("click", (event) => saveDewarp(event.currentTarget, true));
$("dewarp-close").addEventListener("click", () => {
  dewarpEditor = null;
  updateSourcePage();
  $("dewarp-open").focus();
});
for (const input of coord) input.addEventListener("input", () => {
  setOcr();
  selectedRegion = null;
  updateOverlay();
});
$("source-image").addEventListener("click", (event) => {
  const bounds = event.currentTarget.getBoundingClientRect();
  const x = (event.clientX - bounds.left) / bounds.width;
  const y = (event.clientY - bounds.top) / bounds.height;
  if (dewarpEditor) {
    const line = dewarpEditor.lines[dewarpEditor.active];
    const point = [x, y].map((n) => Number(Math.max(0, Math.min(1, n)).toFixed(6)));
    const blank = line.findIndex((entry) => entry.includes(null));
    if (blank >= 0) line[blank] = point;
    else if (line.length < 10) line.push(point);
    renderDewarpFields();
    return;
  }
  if (perspectiveEditor) {
    const next = perspectivePoints().indexOf(null);
    if (next >= 0) {
      [x, y].forEach((value, offset) => {
        perspectiveCoordinates[next * 2 + offset].value =
          Math.min(100, Math.max(0, value * 100)).toFixed(5);
      });
      drawPerspectivePoints();
    }
    return;
  }
  if (!corner) {
    corner = [x, y];
    return;
  }
  const region = [Math.min(x, corner[0]), Math.min(y, corner[1]), Math.abs(x - corner[0]),
    Math.abs(y - corner[1])];
  setOcr();
  setRegion(region);
  updateOverlay();
});
$("document-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, async () => {
    const file = $("file").files[0];
    const name = file?.name || $("expected-name").value.trim();
    if (!name) throw Error("Özgün dosyayı seçin veya beklenen dosya adını girin.");
    const doc = {id: crypto.randomUUID(), name, type: $("type").value};
    if ($("origin").value.trim()) doc.origin = $("origin").value.trim();
    if (dossier.documents.length >= 20) throw Error("En fazla 20 belge eklenebilir.");
    if (file) {
      await upload(doc, file);
      dossier.documents.push(doc);
    } else {
      dossier = await validated({...current(), documents: [...dossier.documents, doc]});
    }
    $("document-form").reset();
    $("document-form").querySelector("details").open = false;
    refresh();
    $("source").value = doc.id;
    changeSource();
    notify(file ? "Belge eklendi. Kaynak bölümünden inceleyebilirsiniz." : "Eksik belge kaydı eklendi.");
  });
});
$("finding-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, async () => {
    const doc = selectedDocument();
    const source = doc ? {kind: "document", document: doc.id} : {kind: "statement"};
    if (doc) {
      if (isImage(doc) || (isPdf(doc) && coord.some((input) => input.value))) {
        source.region = selectedRegion || coord.map((input) => input.valueAsNumber / 100);
        if (sourceMethod) source.method = sourceMethod;
        if (sourceReading) source.ocr = sourceReading;
      }
      if (!isImage(doc)) {
        source.page = $("page").valueAsNumber;
        if ($("line").value) source.line = $("line").valueAsNumber;
      }
      if ($("quote").value.trim()) source.quote = $("quote").value.trim();
    }
    const record = {id: editId || crypto.randomUUID(), event: $("event").value, source};
    for (const field of ["date", "amount", "note"]) if ($(field).value.trim()) record[field] = $(field).value.trim();
    const findings = editId ? dossier.findings.map((row) => row.id === editId ? record : row) :
      [...dossier.findings, record];
    const sourceVersion = source.ocr ? 3 : (source.method || (isPdf(doc) && source.region) ? 2 : 1);
    const version = Math.max(dossier.version, sourceVersion);
    dossier = await validated({...current(), version, findings});
    resetFinding();
    refresh();
    notify("Kayıt kaydedildi.");
  });
});
$("difference-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, async () => {
    const record = {label: $("difference").value, left: $("left").value, right: $("right").value};
    dossier = await validated({...current(), differences: [...dossier.differences, record]});
    event.target.reset();
    refresh();
  });
});
$("missing-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, async () => {
    dossier = await validated({...current(), missing: [...dossier.missing, $("missing").value]});
    event.target.reset();
    refresh();
  });
});
$("save").addEventListener("click", () => action($("save"), async () => {
  const data = await validated(current());
  download(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}), "dosya-v" + data.version + ".json");
}));
$("import").addEventListener("change", () => action($("import-button"), async () => {
  const file = $("import").files[0];
  $("import").value = "";
  if (!file) return;
  if (file.size > 2 * 1024 * 1024) throw Error("JSON en fazla 2 MiB olabilir.");
  if ((dossier.documents.length || dossier.findings.length || dossier.missing.length)
      && !confirm("Açık taslak değiştirilecek. Devam edilsin mi?")) return;
  let incoming;
  try { incoming = JSON.parse(await file.text()); }
  catch { throw Error("Geçerli bir JSON dosyası seçin."); }
  await post("/validate", incoming);
  await post("/reset", {});
  dossier = await validated(incoming);
  infos.clear();
  $("title").value = dossier.title;
  resetFinding();
  refresh();
  notify("Taslak açıldı. Numaralı ekler için özgün dosyaları yeniden ekleyin.");
}));
$("review").addEventListener("click", () => action($("review"), async () => {
  invalidate();
  const draft = current();
  const response = await post("/review", draft);
  const report = await response.json();
  if (draft.title !== $("title").value) return;
  approvedReview = report;
  showReport(approvedReview);
}));
$("confirmed").addEventListener("change", () => {
  $("package").disabled = !$("confirmed").checked || !approvedReview;
});
$("package").addEventListener("click", () => action($("package"), async () => {
  if (!$("confirmed").checked || !approvedReview) return;
  const response = await post("/package", {case: current(), approval: approvedReview.review_id});
  download(await response.blob(), "tuketici-belge-dosyasi.zip");
}));
options($("type"), "Tür seçin", types.map((type) => [type, type]));
refresh();

