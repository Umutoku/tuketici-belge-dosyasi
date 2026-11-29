const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const {execFileSync, spawn} = require("node:child_process");
const {once} = require("node:events");
const {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");

const root = path.resolve(__dirname, "..");
const examples = path.join(root, "examples");

async function main() {
  const scratch = await fs.mkdtemp(path.join(os.tmpdir(), "tuketici-e2e-"));
  const app = spawn(process.env.PYTHON || "python", ["-B", "app.py"], {cwd: root});
  let browser;
  try {
    const output = await Promise.race([once(app.stdout, "data"), once(app, "exit").then(() => {
      throw new Error("Yerel uygulama başlamadı.");
    })]);
    const url = output[0].toString().match(/http:\/\/127\.0\.0\.1:\d+\//)[0];
    browser = await chromium.launch({executablePath: process.env.CHROME || undefined});
    const context = await browser.newContext({viewport: {width: 1360, height: 900}});
    const page = await context.newPage();
    const errors = [], outgoing = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => {
      if (!request.url().startsWith(url) && !request.url().startsWith("blob:")) outgoing.push(request.url());
    });
    await page.goto(url);
    assert.equal(await page.title(), "Tüketici belge dosyası");
    const screenshots = process.env.APP_SCREENSHOTS;
    if (screenshots) {
      await page.screenshot({path: path.join(screenshots, "desktop.png")});
      await page.setViewportSize({width: 375, height: 812});
      await page.screenshot({path: path.join(screenshots, "mobile.png")});
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375);
      await page.setViewportSize({width: 1360, height: 900});
    }
    async function upload(name, type) {
      await page.locator("#file").setInputFiles(path.join(examples, name));
      await page.locator("#type").selectOption(type);
      await page.getByRole("button", {name: "Belgeyi ekle", exact: true}).click();
      try {
        await page.getByRole("status").getByText("Belge eklendi.", {exact: false}).waitFor({timeout: 60_000});
      } catch (error) {
        throw new Error(name + " yüklenemedi · " + await page.locator("#feedback").innerText(), {cause: error});
      }
      await page.locator("#source-view").getByRole("heading", {name, exact: true}).waitFor();
    }
    async function saveFinding(event) {
      const count = await page.locator("#findings li").count();
      await page.getByLabel("Olay adı").fill(event);
      await page.getByRole("button", {name: "Kaydı ekle", exact: true}).click();
      await page.locator("#findings li").nth(count).waitFor();
    }
    async function saveDraft() {
      const pendingDraft = page.waitForEvent("download");
      await page.getByRole("button", {name: "Taslağı JSON olarak kaydet"}).click();
      const file = await pendingDraft;
      const target = path.join(scratch, file.suggestedFilename());
      await file.saveAs(target);
      return JSON.parse(await fs.readFile(target, "utf8"));
    }
    if (process.argv.includes("--auto-corners-auto-lines")) {
      const notice = page.getByText(
        "Bu sayfada otomatik bulunan köşeler ve otomatik satır düzleştirmesi birlikte denendi.", {exact: true}
      );
      for (const [extension, dateCenter, amountCenter] of [
        ["png", [65.5, 34.6], [67.5, 40.2]],
        ["pdf", [67.4, 37.5], [69.2, 43.2]],
      ]) {
        const name = "ornek-oto-kose-oto-satir." + extension;
        const pdf = extension === "pdf";
        await upload(name, "Servis fişi");
        await page.getByText("Ham OCR ile karşılaştır" + (pdf ? " · Sayfa 2" : ""), {exact: true}).click();
        const alternate = page.locator("#candidates details");
        await alternate.getByText(/Otomatik satır düzleştirmesi.*Otomatik bulunan köşeler/).waitFor();
        await alternate.getByText("Bu okumada tarih veya tutar adayı bulunamadı.", {exact: true}).waitFor();
        for (const [value, [x, y], field] of [
          ["2026-11-27", dateCenter, "tarih"], ["1450.00 TL", amountCenter, "tutar"],
        ]) {
          await page.getByRole("button", {name: "Adayı kullan · " + value, exact: true}).click();
          await notice.waitFor();
          const image = page.locator("#source-image");
          await image.evaluate((element) => element.decode());
          const [left, top, width, height] = await page.locator("#overlay").evaluate((overlay) =>
            ["left", "top", "width", "height"].map((key) => parseFloat(overlay.style[key])));
          assert.ok(left < x && x < left + width && left + width < 75);
          assert.ok(top < y && y < top + height && width < 11 && height < 6.5);
          if (pdf) assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
          else {
            const response = await page.request.get(await image.evaluate((element) => element.src));
            assert.deepEqual(await response.body(), await fs.readFile(path.join(examples, name)));
          }
          if (screenshots) {
            await page.locator("#image-frame").screenshot({
              path: path.join(screenshots, "oto-kose-oto-satir-" + extension + "-" + field + ".png")
            });
          }
        }
      }
      const draft = await saveDraft();
      for (const document of draft.documents) {
        assert.equal(document.manual_perspective, undefined);
        assert.equal(document.manual_dewarp, undefined);
      }
      assert.deepEqual(errors, []);
      assert.deepEqual(outgoing, []);
      console.log("Otomatik köşe ve otomatik satır düzleştirmesi tarayıcı doğrulamasından geçti.");
      return;
    }
    if (process.argv.includes("--manual-corners-auto-lines")) {
      const plan = JSON.parse(await fs.readFile(path.join(examples, "ornek-elle-kose-oto-satir-v4.json"), "utf8"));
      const notice = page.getByText(
        "Bu sayfada elle seçilen köşeler ve otomatik satır düzleştirmesi birlikte denendi.", {exact: true}
      );
      const dateCard = () => page.locator("#candidates > .candidate").filter({hasText: "2026-11-27"});
      const readBox = () => page.locator("#overlay").evaluate((overlay) =>
        ["left", "top", "width", "height"].map((key) => parseFloat(overlay.style[key])));
      const boxes = [];
      for (const document of plan.documents) {
        const pdf = document.name.endsWith(".pdf");
        await upload(document.name, "Servis fişi");
        assert.equal(await dateCard().count(), 0);
        await page.getByRole("button", {name: "Köşeleri elle seç", exact: true}).click();
        if (pdf) {
          const input = page.getByLabel("Düzeltilecek PDF sayfası");
          await input.fill("2");
          await input.press("Tab");
        }
        const fields = page.locator("#perspective-coordinates input");
        for (const [index, value] of document.manual_perspective[0].corners.flat().entries()) {
          await fields.nth(index).fill(String(value * 100));
        }
        await page.getByRole("button", {name: "Köşelerle yeniden oku", exact: true}).click();
        await page.getByRole("status").getByText(/Köşe seçimi kaydedildi/)
          .waitFor({timeout: 60_000});
        await notice.waitFor();
        await page.getByText("Ham OCR ile karşılaştır" + (pdf ? " · Sayfa 2" : ""), {exact: true}).click();
        const alternate = page.locator("#candidates details");
        await alternate.getByText(/Elle seçilen köşeler.*Otomatik satır düzleştirmesi/).waitFor();
        assert.equal(await alternate.getByRole("button", {name: /2026-11-27/}).count(), 0);
        await page.getByRole("button", {name: "Adayı kullan · 1450.00 TL", exact: true}).waitFor();
        await dateCard().getByRole("button").click();
        const image = page.locator("#source-image");
        await image.evaluate((element) => element.decode());
        const bounds = await readBox();
        const [left, top, width, height] = bounds;
        assert.ok(left > 59 && left < 66 && top > 29 && top < 39 && width > 6 && width < 11 && height > 1.5);
        if (pdf) assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
        else {
          const original = await page.request.get(await image.evaluate((element) => element.src));
          assert.deepEqual(await original.body(), await fs.readFile(path.join(examples, document.name)));
        }
        if (screenshots) {
          await page.locator("#image-frame").screenshot({
            path: path.join(screenshots, pdf ? "elle-kose-oto-satir-pdf-ozgun.png" : "elle-kose-oto-satir-png-ozgun.png")
          });
        }
        boxes.push(bounds);
        await saveFinding(pdf ? "Otomatik satırlı PDF tarihi" : "Otomatik satırlı PNG tarihi");
      }
      await page.getByRole("button", {name: "Önizlemeyi oluştur", exact: true}).click();
      await page.locator("#report").getByText("Otomatik satırlı PDF tarihi").waitFor();
      await page.getByLabel(/Kronolojiyi ve ekleri inceledim/).check();
      const pendingPackage = page.waitForEvent("download");
      await page.locator("#package").click();
      const zip = path.join(scratch, "elle-kose-oto-satir.zip");
      await (await pendingPackage).saveAs(zip);
      const extracted = path.join(scratch, "elle-kose-oto-satir");
      execFileSync(process.env.PYTHON || "python", ["-m", "zipfile", "-e", zip, extracted]);
      const draftPath = path.join(extracted, "dosya-v4.json");
      const draft = JSON.parse(await fs.readFile(draftPath, "utf8"));
      for (const [index, document] of draft.documents.entries()) {
        assert.equal(document.manual_dewarp, undefined);
        assert.equal(document.manual_perspective[0].page, index + 1);
        assert.deepEqual(await fs.readFile(path.join(extracted, "ekler", "Ek-0" + (index + 1) + "-" + document.name)),
          await fs.readFile(path.join(examples, document.name)));
      }
      const restored = draft.documents[1].name;
      const html = await fs.readFile(path.join(extracted, "kronoloji.html"), "utf8");
      assert.ok(html.includes("ekler/Ek-02-" + restored + "#page=2"));
      page.once("dialog", (dialog) => dialog.accept());
      await page.locator("#import").setInputFiles(draftPath);
      await page.getByRole("status").getByText(/Taslak açıldı/).waitFor();
      const row = page.locator("#documents .document-row").filter({hasText: restored});
      await row.locator('input[type="file"]').setInputFiles(path.join(examples, restored));
      await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor({timeout: 60_000});
      await row.getByRole("button", {name: "Kaynağı aç", exact: true}).click();
      await dateCard().getByRole("button").click();
      assert.deepEqual(await readBox(), boxes[1]);
      await notice.waitFor();
      assert.deepEqual(errors, []);
      assert.deepEqual(outgoing, []);
      console.log("Elle köşe ve otomatik satır düzleştirmesi tarayıcı doğrulamasından geçti.");
      return;
    }
    await page.getByLabel("Dosya başlığı").fill("Tarayıcı testi");
    await upload("ornek-fatura.pdf", "Fatura");
    await page.getByRole("button", {name: "Adayı kullan · 2026-11-12", exact: true}).click();
    assert.equal(await page.locator("#page").inputValue(), "2");
    assert.equal(await page.locator("#line").inputValue(), "2");
    assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
    const pdfResponse = await page.request.get(await page.locator("#open-source").evaluate((a) => a.href));
    assert.equal(pdfResponse.headers()["content-type"], "application/pdf");
    assert.deepEqual(await pdfResponse.body(), await fs.readFile(path.join(examples, "ornek-fatura.pdf")));
    await saveFinding("Satış");
    await page.locator("#source").selectOption({label: "Ek 1 · ornek-fatura.pdf"});
    await page.getByRole("button", {name: "Adayı kullan · 1250.00 TL", exact: true}).click();
    await saveFinding("Fatura toplamı");

    await upload("ornek-siparis.png", "Ekran görüntüsü");
    const img = page.locator("#source-image");
    await img.evaluate((image) => image.decode());
    const dimensions = await img.boundingBox();
    await img.click({position: {x: Math.round(dimensions.width * .07), y: Math.round(dimensions.height * .44)}});
    await img.click({position: {x: Math.round(dimensions.width * .62), y: Math.round(dimensions.height * .64)}});
    await page.locator("#overlay").waitFor();
    await page.getByRole("button", {name: "Adayı kullan · 2026-11-13", exact: true}).click();
    assert.equal(await page.locator("#date").inputValue(), "2026-11-13");
    assert.match(await page.locator("#candidates").innerText(), /OCR adayı · okuma puanı/);
    const imageLeft = await page.locator("#overlay").evaluate((box) => parseFloat(box.style.left));
    assert.ok(imageLeft > 27 && imageLeft < 30, "Görseldeki tarih sözcüğü işaretlenmeli.");
    await saveFinding("Satış");

    await upload("ornek-servis.txt", "Servis fişi");
    await page.getByRole("button", {name: "Adayı kullan · 950.00 TL", exact: true}).click();
    await saveFinding("Servis tutarı");
    await page.locator("#date").fill("2026-11-15");
    await saveFinding("Telefon görüşmesi");
    await page.getByLabel("Hesap adı").fill("Servis tutarı karşılaştırması");
    await page.locator("#left").selectOption({label: "Fatura toplamı · 1250.00 TL"});
    await page.locator("#right").selectOption({label: "Servis tutarı · 950.00 TL"});
    await page.getByRole("button", {name: "Farkı ekle", exact: true}).click();
    await page.locator("#differences li").getByText("Servis tutarı karşılaştırması").waitFor();
    await page.getByLabel("Beklenen belge veya bilgi").fill("Ödeme dekontu");
    await page.getByRole("button", {name: "Eksik girdi ekle", exact: true}).click();
    await page.locator("#missing-list li").getByText("Ödeme dekontu").waitFor();
    await upload("ornek-taranmis.pdf", "Servis fişi");
    const scanned = page.getByRole("button", {name: "Adayı kullan · 2026-11-20", exact: true});
    await scanned.click();
    assert.equal(await page.locator("#page").inputValue(), "2");
    assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
    await img.evaluate((image) => image.decode());
    assert.match(await img.getAttribute("src"), /\/preview\/.+\/2$/);
    await page.locator("#overlay").waitFor();
    const pdfLeft = await page.locator("#overlay").evaluate((box) => parseFloat(box.style.left));
    assert.ok(pdfLeft > 32 && pdfLeft < 34, "İkinci PDF sayfasındaki tarih sözcüğü işaretlenmeli.");
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "ocr-live.png")});
    }
    await page.locator("#page").fill("1");
    assert.equal(await page.locator("#image-frame").isHidden(), true);
    await scanned.click();
    await saveFinding("Taramadaki cihaz teslimi");
    await page.getByRole("button", {name: "Önizlemeyi oluştur", exact: true}).click();
    await page.locator("#report").getByText("Tarih çelişkisi", {exact: true}).waitFor();
    assert.match(await page.locator("#report").innerText(), /2026-11-12[\s\S]*2026-11-13/);
    assert.match(await page.locator("#report").innerText(), /1250.00 TL − \(950.00 TL\) = 300.00 TL/);
    assert.match(await page.locator("#report").innerText(), /Kullanıcı beyanı/);
    assert.match(await page.locator("#report").innerText(), /Ödeme dekontu/);
    assert.match(await page.locator("#report .image-frame span").first().getAttribute("style"), /width:/);
    await page.locator('#report img[src*="/preview/"]').evaluate((image) => image.decode());
    assert.equal(await page.locator("#package").isDisabled(), true);
    await page.getByLabel(/Kronolojiyi ve ekleri inceledim/).check();
    const pending = page.waitForEvent("download");
    await page.locator("#package").click();
    const name = path.join(scratch, "tuketici-belge-dosyasi.zip");
    await (await pending).saveAs(name);
    if (screenshots) await fs.copyFile(name, path.join(screenshots, "ui-test.zip"));
    const extracted = path.join(scratch, "extracted");
    execFileSync(process.env.PYTHON || "python", ["-m", "zipfile", "-e", name, extracted]);
    const staticReport = await context.newPage();
    await staticReport.goto(pathToFileURL(path.join(extracted, "kronoloji.html")).href);
    await staticReport.getByText("Tarih çelişkisi", {exact: true}).waitFor();
    const staticImage = staticReport.locator(".image img").first();
    await staticImage.evaluate((image) => image.decode());
    assert.match(await staticReport.locator(".image span").first().getAttribute("style"), /width:/);
    assert.equal(await staticReport.locator('a[href$="#page=2"]').count(), 4);
    const scanInZip = staticReport.locator('img[src="gorunumler/Ek-04-sayfa-2.png"]');
    await scanInZip.evaluate((image) => image.decode());
    if (screenshots) {
      await scanInZip.locator("..").screenshot({path: path.join(screenshots, "ocr-zip.png")});
    }
    assert.deepEqual(await fs.readFile(path.join(extracted, "ekler", "Ek-01-ornek-fatura.pdf")),
      await fs.readFile(path.join(examples, "ornek-fatura.pdf")));
    if (screenshots) {
      await staticReport.screenshot({path: path.join(screenshots, "archive.png"), fullPage: true});
    }
    await staticReport.close();
    await page.getByLabel("Dosya başlığı").fill("Değişiklik yapıldı");
    assert.equal(await page.locator("#package").isDisabled(), true);
    assert.equal(await page.locator("#approval").isHidden(), true);

    const draft = await saveDraft();
    assert.equal(draft.version, 3);
    assert.equal(draft.findings.length, 6);
    assert.equal(draft.documents.length, 4);
    assert.equal(draft.findings.filter((row) => row.source.method === "ocr").length, 2);
    page.once("dialog", (dialog) => dialog.accept());
    await page.locator("#import").setInputFiles(path.join(examples, "ornek-dosya-v1.json"));
    await page.getByRole("status").getByText("Taslak açıldı.", {exact: false}).waitFor();
    assert.equal(await page.getByLabel("Dosya başlığı").inputValue(), "Örnek ürün dosyası");
    assert.equal(await page.locator("#documents .warning").count(), 4);
    const row = page.locator("#documents .document-row").filter({hasText: "ornek-fatura.pdf"});
    await row.locator('input[type="file"]').setInputFiles({
      name: "ornek-fatura.pdf", mimeType: "application/pdf",
      buffer: Buffer.concat([await fs.readFile(path.join(examples, "ornek-fatura.pdf")), Buffer.from("\n")])
    });
    await page.getByRole("status").getByText("SHA-256 özeti eşleşmedi", {exact: false}).waitFor();
    await row.locator('input[type="file"]').setInputFiles(path.join(examples, "ornek-fatura.pdf"));
    await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor();
    assert.equal(await page.locator("#documents .warning").count(), 3);
    await page.getByText("Belge henüz elimde yok", {exact: true}).click();
    await page.getByLabel("Beklenen dosya adı").fill("dekont.pdf");
    await page.locator("#type").selectOption("Diğer");
    await page.getByRole("button", {name: "Belgeyi ekle", exact: true}).click();
    await page.getByRole("status").getByText("Eksik belge kaydı eklendi.", {exact: true}).waitFor();
    assert.equal(await page.locator("#documents .warning").count(), 4);
    await page.getByRole("button", {name: "Önizlemeyi oluştur", exact: true}).click();
    await page.locator("#report").getByRole("link", {name: /ornek-fatura.pdf · sayfa 2/}).first().waitFor();
    if (screenshots) {
      await page.locator("#preview-heading").scrollIntoViewIfNeeded();
      await page.screenshot({path: path.join(screenshots, "review.png")});
    }

    await upload("ornek-egik-tarama.png", "Ekran görüntüsü");
    const skewed = page.locator("#candidates > .candidate").filter({hasText: "2026-11-20"});
    await skewed.getByText(/Düzeltilmiş OCR · okuma puanı 95/).waitFor();
    await skewed.getByRole("button").click();
    await page.locator("#overlay").waitFor();
    const sourceLeft = () => page.locator("#overlay").evaluate((box) => parseFloat(box.style.left));
    const adjustedLeft = await sourceLeft();
    assert.ok(adjustedLeft > 31 && adjustedLeft < 34);
    const skewImage = await page.request.get(await img.evaluate((element) => element.src));
    assert.deepEqual(await skewImage.body(), await fs.readFile(path.join(examples, "ornek-egik-tarama.png")));
    await page.getByText("Ham OCR ile karşılaştır", {exact: true}).click();
    const skewRaw = page.locator("#candidates details .candidate").filter({hasText: "2026-11-20"});
    await skewRaw.getByText(/26\/100.*Düşük güven/).waitFor();
    await skewRaw.getByRole("button").click();
    assert.ok(Math.abs(adjustedLeft - await sourceLeft()) < 1);
    await skewed.getByRole("button").click();
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "egim-ozgun-isaret.png")});
    }
    await saveFinding("Eğik taramadaki tarih");

    await upload("ornek-soluk-tarama.pdf", "Servis fişi");
    const faintAdjusted = page.locator("#candidates > .candidate").filter({hasText: "2026-11-20"});
    await faintAdjusted.getByText(/Düzeltilmiş OCR · okuma puanı 48.*Düşük güven/).waitFor();
    await faintAdjusted.getByRole("button").click();
    assert.equal(await page.locator("#page").inputValue(), "2");
    assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
    await img.evaluate((image) => image.decode());
    const faintAdjustedLeft = await sourceLeft();
    assert.ok(faintAdjustedLeft > 32 && faintAdjustedLeft < 34);
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "kontrast-ozgun-isaret.png")});
    }
    await saveFinding("Kontrastla okunan tarih");
    await page.locator("#source").selectOption({label: "Ek 7 · ornek-soluk-tarama.pdf"});
    await page.getByText("Ham OCR ile karşılaştır · Sayfa 2", {exact: true}).click();
    const faint = page.locator("#candidates details .candidate").filter({hasText: "2028-11-20"});
    await faint.getByText(/Düşük güven/).waitFor();
    await faint.getByRole("button").click();
    assert.ok(Math.abs(faintAdjustedLeft - await sourceLeft()) < 1);
    await img.evaluate((image) => image.decode());
    assert.equal(await page.locator("#page").inputValue(), "2");
    await saveFinding("Soluk taramadaki tarih");
    const before = (await saveDraft()).findings.find((f) => f.event === "Soluk taramadaki tarih");
    assert.equal(before.source.ocr.value, "2028-11-20");
    assert.equal(before.date, "2028-11-20");
    await page.locator("#findings li").filter({hasText: "Soluk taramadaki tarih"})
      .getByRole("button", {name: "Düzenle", exact: true}).click();
    await page.locator("#ocr-reading").getByText(/2028-11-20/).waitFor();
    await page.locator("#date").fill("2026-11-20");
    await page.locator("#quote").fill("Teslim tarihi: 20.11.2026");
    await page.getByRole("button", {name: "Değişikliği kaydet", exact: true}).click();
    await page.locator("#findings li").filter({hasText: "Soluk taramadaki tarih"})
      .getByText(/2026-11-20/).waitFor();
    const correctedDraft = await saveDraft();
    const corrected = correctedDraft.findings.find((f) => f.id === before.id);
    assert.equal(corrected.date, "2026-11-20");
    assert.deepEqual(corrected.source, {...before.source, quote: "Teslim tarihi: 20.11.2026"});
    const contrasted = correctedDraft.findings.find((f) => f.event === "Kontrastla okunan tarih");
    assert.equal(contrasted.source.ocr.confidence, 48);
    assert.equal(contrasted.source.page, 2);
    assert.ok(Math.abs(contrasted.source.region[0] * 100 - faintAdjustedLeft) < .0001);

    async function sourceBox() {
      return page.locator("#overlay").evaluate((overlay) =>
        ["left", "top", "width", "height"].map((key) => parseFloat(overlay.style[key])));
    }
    const sidewaysName = "ornek-yan-tarama.png";
    const cameraName = "ornek-perspektif-tarama.pdf";
    await upload(sidewaysName, "Servis fişi");
    await page.getByText("Ham OCR ile karşılaştır", {exact: true}).click();
    const sidewaysRaw = page.locator("#candidates details");
    await sidewaysRaw.getByText("Yön düzeltmesi -90°", {exact: true}).waitFor();
    await sidewaysRaw.getByText("Bu okumada tarih veya tutar adayı bulunamadı.").waitFor();
    const chooseDate = () => page.locator("#candidates > .candidate")
      .filter({hasText: "2026-11-24"}).getByRole("button");
    await chooseDate().click();
    await img.evaluate((image) => image.decode());
    const [sx, sy, sw, sh] = await sourceBox();
    assert.ok(sx > 29 && sx < 34 && sy > 40 && sy < 46 && sw < 5 && sh > 18);
    const sidewaysBytes = await page.request.get(await img.evaluate((image) => image.src));
    assert.deepEqual(await sidewaysBytes.body(), await fs.readFile(path.join(examples, sidewaysName)));
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "yan-ozgun-isaret.png")});
    }
    await saveFinding("Yan taramadaki teslim tarihi");

    await upload(cameraName, "Servis fişi");
    await page.getByText("Ham OCR ile karşılaştır · Sayfa 2", {exact: true}).click();
    const cameraRaw = page.locator("#candidates details");
    await cameraRaw.getByText("Perspektif düzeltmesi", {exact: true}).waitFor();
    await cameraRaw.getByRole("button", {name: "Adayı kullan · 1275.00 TL", exact: true}).waitFor();
    assert.equal(await cameraRaw.getByRole("button", {name: /2026-11-24/}).count(), 0);
    await chooseDate().click();
    const cameraView = await img.evaluate(async (image) => {
      await image.decode();
      return image.src;
    });
    assert.match(cameraView, /\/preview\/.+\/2$/);
    assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
    const [px, py, pw, ph] = await sourceBox();
    assert.ok(px > 39 && px < 43 && py > 24 && py < 28 && pw > 10 && ph > 2);
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "perspektif-ozgun-isaret.png")});
    }
    await saveFinding("Perspektifli taramadaki teslim tarihi");

    const manualPng = "ornek-elle-kose.png";
    const manualPdf = "ornek-elle-kose.pdf";
    const openCorners = () => page.getByRole("button", {name: "Köşeleri elle seç", exact: true}).click();
    const applyCorners = () => page.getByRole("button", {name: "Köşelerle yeniden oku", exact: true}).click();
    const manualDate = () => page.locator("#candidates > .candidate").filter({hasText: "2026-11-25"});
    await upload(manualPng, "Servis fişi");
    await openCorners();
    await img.evaluate((image) => image.decode());
    const rasterBox = await img.boundingBox();
    for (const [x, y] of [[219, 63], [644, 120], [825, 798], [88, 759]]) {
      await img.click({position: {x: Math.round(x / 900 * rasterBox.width), y: Math.round(y / 865 * rasterBox.height)}});
    }
    await page.getByText("4 / 4 köşe seçildi.", {exact: true}).waitFor();
    assert.equal(await page.locator("#perspective-points span:visible").count(), 4);
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "elle-kose-secimi.png")});
    }
    await applyCorners();
    await page.getByRole("status").getByText(/Köşe seçimi kaydedildi/).waitFor();
    await manualDate().getByRole("button").click();
    const [mx, my] = await sourceBox();
    assert.ok(mx > 39 && mx < 43 && my > 24 && my < 28);
    await saveFinding("PNG elle seçilen tarih");

    await upload(manualPdf, "Servis fişi");
    assert.equal(await manualDate().count(), 0);
    await openCorners();
    const pdfPage = page.getByLabel("Düzeltilecek PDF sayfası");
    await pdfPage.fill("2");
    await pdfPage.press("Tab");
    assert.equal(await page.locator("#page").inputValue(), "2");
    await img.evaluate((image) => image.decode());
    const cornerInputs = page.locator("#perspective-coordinates input");
    const points = [[255, 64], [614, 155], [845, 814], [54, 717]];
    async function enterCorners(order) {
      for (const [index, cornerIndex] of order.entries()) {
        const [x, y] = points[cornerIndex];
        await cornerInputs.nth(index * 2).fill(String(x / 9));
        await cornerInputs.nth(index * 2 + 1).fill(String(y / 8.65));
      }
    }
    await enterCorners([0, 2, 1, 3]);
    await applyCorners();
    await page.getByRole("status").getByText(/Köşeleri sol üst/).waitFor();
    await enterCorners([0, 1, 2, 3]);
    await applyCorners();
    await page.getByRole("status").getByText(/Köşe seçimi kaydedildi/).waitFor();
    await manualDate().getByRole("button").click();
    const manualBox = await sourceBox();
    const [qx, qy] = manualBox;
    assert.ok(qx > 41 && qx < 44 && qy > 22 && qy < 26);
    assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
    if (screenshots) {
      await page.locator("#image-frame").screenshot({path: path.join(screenshots, "elle-kose-ozgun-isaret.png")});
    }
    await saveFinding("PDF elle seçilen tarih");

    const curvedPng = "ornek-kivrimli-tarama.png";
    const curvedPdf = "ornek-kivrimli-tarama.pdf";
    for (const [name, pdf, rawScore] of [[curvedPng, false, 32], [curvedPdf, true, 79]]) {
      await upload(name, "Servis fişi");
      await page.getByText("Ham OCR ile karşılaştır" + (pdf ? " · Sayfa 2" : ""), {exact: true}).click();
      const raw = page.locator("#candidates details");
      await raw.getByText("Kıvrım düzleştirmesi", {exact: true}).waitFor();
      await raw.getByText(new RegExp("okuma puanı " + rawScore + "/100")).waitFor();
      assert.equal(await raw.getByRole("button", {name: /2026-11-27/}).count(), 0);
      const flattened = page.locator("#candidates > .candidate").filter({hasText: "2026-11-27"});
      await flattened.getByText(/Düzeltilmiş OCR · okuma puanı 96/).waitFor();
      await flattened.getByRole("button").click();
      await img.evaluate((image) => image.decode());
      const [x, y, w, h] = await sourceBox();
      assert.ok(x > 71 && x < 74 && y > 33 && y < 38 && w > 12 && w < 15 && h > 4);
      if (pdf) {
        assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
      } else {
        const png = await page.request.get(await img.evaluate((image) => image.src));
        assert.deepEqual(await png.body(), await fs.readFile(path.join(examples, name)));
      }
      if (screenshots) {
        await page.locator("#image-frame").screenshot({
          path: path.join(screenshots, pdf ? "kivrim-pdf-ozgun-isaret.png" : "kivrim-png-ozgun-isaret.png")
        });
      }
      await saveFinding(pdf ? "Kıvrımlı PDF teslim tarihi" : "Kıvrımlı PNG teslim tarihi");
    }

    const traceX = [.06, .20, .35, .50, .65, .80, .94];
    const traceOffsets = [[.027, -.047, .040, 0, .045, -.054, .025],
      [-.046, .045, -.046, 0, -.04, .053, -.043],
      [.034, -.050, .045, 0, .050, -.047, .031]];
    const tracePng = "ornek-elle-satir.png";
    const tracePdf = "ornek-elle-satir.pdf";
    const traceDate = () => page.locator("#candidates > .candidate").filter({hasText: "2026-11-28"});
    const openTrace = () => page.getByRole("button", {name: "Metin satırlarını elle düzleştir", exact: true}).click();
    const storedTraceBoxes = [];
    for (const [name, pdf] of [[tracePng, false], [tracePdf, true]]) {
      await upload(name, "Servis fişi");
      assert.equal(await traceDate().count(), 0);
      await openTrace();
      if (pdf) {
        const tracePage = page.getByLabel("Düzleştirilecek PDF sayfası");
        await tracePage.fill("2");
        await tracePage.press("Tab");
        assert.equal(await page.locator("#page").inputValue(), "2");
      }
      await img.evaluate((image) => image.decode());
      const box = await img.boundingBox();
      for (const [row, base] of [.26, .51, .77].entries()) {
        if (row === 2) await page.getByRole("button", {name: "Satır ekle", exact: true}).click();
        else await page.getByLabel("Nokta eklenecek satır").selectOption(String(row));
        for (const [i, x] of traceX.entries()) {
          const y = base + traceOffsets[row][i] * (pdf ? -1 : 1);
          if (pdf) {
            await page.getByRole("button", {name: "Nokta ekle", exact: true}).click();
            await page.getByLabel("Nokta " + (i + 1) + " X (%)", {exact: true}).fill(String(x * 100));
            await page.getByLabel("Nokta " + (i + 1) + " Y (%)", {exact: true}).fill(String(y * 100));
          } else {
            await img.click({position: {x: Math.round(x * box.width), y: Math.round(y * box.height)}});
          }
        }
      }
      assert.equal(await page.locator("#dewarp-points span:visible").count(), 21);
      if (screenshots && !pdf) {
        await page.locator("#image-frame").screenshot({path: path.join(screenshots, "elle-satir-noktalari.png")});
      }
      await page.getByRole("button", {name: "Düzleştir ve yeniden oku", exact: true}).click();
      await page.getByRole("status").getByText(/Satır kontrol noktaları kaydedildi/).waitFor();
      await page.getByRole("button", {name: "Adayı kullan · 1825.00 TL", exact: true}).waitFor();
      await traceDate().getByRole("button").click();
      const bounds = await sourceBox();
      const [x, y, w, h] = bounds;
      assert.ok(x > 66 && x < 70 && y > 16 && y < 23 && w > 12 && w < 17 && h > 8);
      if (pdf) assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
      else {
        const png = await page.request.get(await img.evaluate((image) => image.src));
        assert.deepEqual(await png.body(), await fs.readFile(path.join(examples, tracePng)));
      }
      if (screenshots && pdf) {
        await page.locator("#image-frame").screenshot({path: path.join(screenshots, "elle-satir-ozgun-isaret.png")});
      }
      storedTraceBoxes.push(bounds);
      await saveFinding(pdf ? "Elle düzleştirilen PDF tarihi" : "Elle düzleştirilen PNG tarihi");
    }

    const combined = JSON.parse(await fs.readFile(path.join(examples, "ornek-birlesik-v5.json"), "utf8"));
    const combinedBoxes = [];
    async function enterTracePlan(lines) {
      for (const [row, points] of lines.entries()) {
        if (row >= 2) await page.getByRole("button", {name: "Satır ekle", exact: true}).click();
        else await page.getByLabel("Nokta eklenecek satır").selectOption(String(row));
        for (const [i, [x, y]] of points.entries()) {
          await page.getByRole("button", {name: "Nokta ekle", exact: true}).click();
          await page.getByLabel("Nokta " + (i + 1) + " X (%)", {exact: true}).fill(String(x * 100));
          await page.getByLabel("Nokta " + (i + 1) + " Y (%)", {exact: true}).fill(String(y * 100));
        }
      }
    }
    for (const plan of combined.documents) {
      const pdf = plan.name.endsWith(".pdf");
      await upload(plan.name, "Servis fişi");
      await openCorners();
      if (pdf) {
        const pageNumber = page.getByLabel("Düzeltilecek PDF sayfası");
        await pageNumber.fill("2");
        await pageNumber.press("Tab");
      }
      const fields = page.locator("#perspective-coordinates input");
      for (const [index, value] of plan.manual_perspective[0].corners.flat().entries()) {
        await fields.nth(index).fill(String(value * 100));
      }
      await applyCorners();
      await page.getByRole("status").getByText(/Köşe seçimi kaydedildi/).waitFor();
      assert.equal(await traceDate().count(), 0);
      await openTrace();
      await enterTracePlan(plan.manual_dewarp[0].lines);
      await page.getByRole("button", {name: "Düzleştir ve yeniden oku", exact: true}).click();
      await page.getByRole("status").getByText(/Satır kontrol noktaları kaydedildi/).waitFor();
      await page.getByText("Bu sayfada kayıtlı köşeler ve satır noktaları birlikte kullanılıyor.").waitFor();
      await page.getByRole("button", {name: "Adayı kullan · 1825.00 TL", exact: true}).waitFor();
      await traceDate().getByRole("button").click();
      await img.evaluate((image) => image.decode());
      const bounds = await sourceBox();
      const [left, top, width, height] = bounds;
      assert.ok(left > 55 && left < 62 && top > 22 && top < 28 && width > 6 && width < 10 && height > 3);
      if (pdf) assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
      if (screenshots) {
        await page.locator("#image-frame").screenshot({
          path: path.join(screenshots, pdf ? "birlesik-pdf-ozgun.png" : "birlesik-png-ozgun.png")
        });
      }
      combinedBoxes.push(bounds);
      await saveFinding(pdf ? "Birleşik PDF teslim tarihi" : "Birleşik PNG teslim tarihi");
    }

    const automaticCombined = JSON.parse(await fs.readFile(path.join(examples, "ornek-oto-kose-satir-v5.json"), "utf8"));
    const automaticBoxes = [];
    const automaticNotice = page.getByText(
      "Bu sayfada otomatik bulunan köşeler ve elle seçilen satır noktaları birlikte denendi.", {exact: true}
    );
    for (const plan of automaticCombined.documents) {
      const pdf = plan.name.endsWith(".pdf");
      await upload(plan.name, "Servis fişi");
      assert.equal(await traceDate().count(), 0);
      await openTrace();
      if (pdf) {
        const pageNumber = page.getByLabel("Düzleştirilecek PDF sayfası");
        await pageNumber.fill("2");
        await pageNumber.press("Tab");
      }
      await enterTracePlan(plan.manual_dewarp[0].lines);
      await page.getByRole("button", {name: "Düzleştir ve yeniden oku", exact: true}).click();
      await page.getByRole("status").getByText(/Satır kontrol noktaları kaydedildi/).waitFor();
      await automaticNotice.waitFor();
      await page.getByText("Ham OCR ile karşılaştır" + (pdf ? " · Sayfa 2" : ""), {exact: true}).click();
      await page.locator("#candidates details").getByText(/Otomatik bulunan köşeler/).waitFor();
      await page.getByRole("button", {name: "Adayı kullan · 1825.00 TL", exact: true}).waitFor();
      await traceDate().getByRole("button").click();
      await img.evaluate((image) => image.decode());
      const bounds = await sourceBox();
      const [left, top, width, height] = bounds;
      assert.ok(left > 55 && left < 63 && top > 22 && top < 28 && width > 6 && width < 10 && height > 3);
      if (pdf) assert.match(await page.locator("#open-source").getAttribute("href"), /#page=2$/);
      if (screenshots) {
        await page.locator("#image-frame").screenshot({
          path: path.join(screenshots, pdf ? "oto-kose-satir-pdf-ozgun.png" : "oto-kose-satir-png-ozgun.png")
        });
      }
      automaticBoxes.push(bounds);
      await saveFinding(pdf ? "Otomatik köşeli PDF tarihi" : "Otomatik köşeli PNG tarihi");
    }

    await page.getByRole("button", {name: "Önizlemeyi oluştur", exact: true}).click();
    const evidence = page.locator("#report article").filter({hasText: "Soluk taramadaki tarih"});
    await evidence.getByText(/2028-11-20.*Düşük güven.*Elle düzeltildi/).waitFor();
    assert.match(await evidence.getByRole("link").getAttribute("href"), /#page=2$/);
    await evidence.locator(".image-frame img").evaluate((image) => image.decode());
    if (screenshots) {
      await evidence.screenshot({path: path.join(screenshots, "ocr-duzeltilmis.png")});
    }
    await page.getByLabel(/Kronolojiyi ve ekleri inceledim/).check();
    const correctionPending = page.waitForEvent("download");
    await page.locator("#package").click();
    const correctionZip = path.join(scratch, "duzeltilmis.zip");
    await (await correctionPending).saveAs(correctionZip);
    const correctionDir = path.join(scratch, "duzeltilmis");
    execFileSync(process.env.PYTHON || "python", ["-m", "zipfile", "-e", correctionZip, correctionDir]);
    const correctionReport = await fs.readFile(path.join(correctionDir, "kronoloji.html"), "utf8");
    assert.match(correctionReport, /2028-11-20.*Düşük güven.*Elle düzeltildi/);
    assert.match(correctionReport, /Ek-07-ornek-soluk-tarama\.pdf#page=2/);
    assert.match(correctionReport, /Ek-09-ornek-perspektif-tarama\.pdf#page=2/);
    assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-07-ornek-soluk-tarama.pdf")),
      await fs.readFile(path.join(examples, "ornek-soluk-tarama.pdf")));
    assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-09-" + cameraName)),
      await fs.readFile(path.join(examples, cameraName)));
    assert.match(correctionReport, /Ek-11-ornek-elle-kose\.pdf#page=2/);
    assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-11-" + manualPdf)),
      await fs.readFile(path.join(examples, manualPdf)));
    assert.match(correctionReport, /Ek-13-ornek-kivrimli-tarama\.pdf#page=2/);
    for (const [number, name] of [[12, curvedPng], [13, curvedPdf]]) {
      assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-" + number + "-" + name)),
        await fs.readFile(path.join(examples, name)));
    }
    assert.match(correctionReport, /Ek-15-ornek-elle-satir\.pdf#page=2/);
    for (const [number, name] of [[14, tracePng], [15, tracePdf]]) {
      assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-" + number + "-" + name)),
        await fs.readFile(path.join(examples, name)));
    }
    assert.match(correctionReport, /Ek-17-ornek-birlesik-tarama\.pdf#page=2/);
    for (const [index, plan] of combined.documents.entries()) {
      assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-" + (16 + index) + "-" + plan.name)),
        await fs.readFile(path.join(examples, plan.name)));
    }
    assert.match(correctionReport, /Ek-19-ornek-oto-kose-satir\.pdf#page=2/);
    for (const [index, plan] of automaticCombined.documents.entries()) {
      assert.deepEqual(await fs.readFile(path.join(correctionDir, "ekler", "Ek-" + (18 + index) + "-" + plan.name)),
        await fs.readFile(path.join(examples, plan.name)));
    }
    const manualDraftPath = path.join(correctionDir, "dosya-v5.json");
    const manualDraft = JSON.parse(await fs.readFile(manualDraftPath, "utf8"));
    for (const [name, number] of [[manualPng, 1], [manualPdf, 2]]) {
      const stored = manualDraft.documents.find((doc) => doc.name === name);
      assert.equal(stored.manual_perspective[0].page, number);
      assert.equal(stored.manual_perspective[0].corners.length, 4);
    }
    for (const [name, number] of [[tracePng, 1], [tracePdf, 2]]) {
      const stored = manualDraft.documents.find((doc) => doc.name === name);
      assert.equal(stored.manual_dewarp[0].page, number);
      assert.deepEqual(stored.manual_dewarp[0].lines.map((line) => line.length), [7, 7, 7]);
    }
    for (const plan of combined.documents) {
      const stored = manualDraft.documents.find((doc) => doc.name === plan.name);
      assert.equal(stored.manual_perspective[0].page, plan.manual_perspective[0].page);
      assert.equal(stored.manual_dewarp[0].page, plan.manual_dewarp[0].page);
    }
    for (const plan of automaticCombined.documents) {
      const stored = manualDraft.documents.find((doc) => doc.name === plan.name);
      assert.equal(stored.manual_perspective, undefined);
      assert.equal(stored.manual_dewarp[0].page, plan.manual_dewarp[0].page);
    }
    page.once("dialog", (dialog) => dialog.accept());
    await page.locator("#import").setInputFiles(manualDraftPath);
    await page.getByRole("status").getByText(/Taslak açıldı/).waitFor();
    const restoredPdf = page.locator("#documents .document-row").filter({hasText: manualPdf});
    await restoredPdf.locator('input[type="file"]').setInputFiles(path.join(examples, manualPdf));
    await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor();
    await restoredPdf.getByRole("button", {name: "Kaynağı aç", exact: true}).click();
    await manualDate().getByRole("button").click();
    assert.deepEqual(await sourceBox(), manualBox);
    await openCorners();
    await page.getByText("4 / 4 köşe seçildi.", {exact: true}).waitFor();
    await page.getByRole("button", {name: "Otomatik algılamaya dön", exact: true}).click();
    await page.getByRole("status").getByText("Otomatik algılamaya dönüldü.", {exact: true}).waitFor();
    assert.equal(await manualDate().count(), 0);
    const restoredTrace = page.locator("#documents .document-row").filter({hasText: tracePdf});
    await restoredTrace.locator('input[type="file"]').setInputFiles(path.join(examples, tracePdf));
    await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor();
    await restoredTrace.getByRole("button", {name: "Kaynağı aç", exact: true}).click();
    await traceDate().getByRole("button").click();
    assert.deepEqual(await sourceBox(), storedTraceBoxes[1]);
    await openTrace();
    assert.equal(await page.locator("#dewarp-points span:visible").count(), 21);
    await page.getByRole("button", {name: "Satır düzleştirmesini kaldır", exact: true}).click();
    await page.getByRole("status").getByText("Elle satır düzleştirmesi kaldırıldı.", {exact: true}).waitFor();
    assert.equal(await traceDate().count(), 0);
    const combinedPdf = combined.documents[1].name;
    const restoredCombined = page.locator("#documents .document-row").filter({hasText: combinedPdf});
    await restoredCombined.locator('input[type="file"]').setInputFiles(path.join(examples, combinedPdf));
    await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor();
    await restoredCombined.getByRole("button", {name: "Kaynağı aç", exact: true}).click();
    await traceDate().getByRole("button").click();
    assert.deepEqual(await sourceBox(), combinedBoxes[1]);
    await page.getByText("Bu sayfada kayıtlı köşeler ve satır noktaları birlikte kullanılıyor.").waitFor();
    const autoPdf = automaticCombined.documents[1].name;
    const restoredAuto = page.locator("#documents .document-row").filter({hasText: autoPdf});
    await restoredAuto.locator('input[type="file"]').setInputFiles(path.join(examples, autoPdf));
    await page.getByRole("status").getByText("Özgün dosya eklendi.", {exact: true}).waitFor();
    await restoredAuto.getByRole("button", {name: "Kaynağı aç", exact: true}).click();
    await traceDate().getByRole("button").click();
    assert.deepEqual(await sourceBox(), automaticBoxes[1]);
    await automaticNotice.waitFor();
    assert.deepEqual(errors, []);
    assert.deepEqual(outgoing, []);
    console.log("Tarayıcı akışı başarılı. Belge yükleme, kaynak seçimi, onaylı ZIP, JSON ve yerel istekler doğrulandı.");
  } finally {
    if (browser) await browser.close();
    app.kill();
    await fs.rm(scratch, {recursive: true, force: true});
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

