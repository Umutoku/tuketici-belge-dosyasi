# Tüketici Belge Dosyası · Windows x64

1. ZIP'i bilgisayarınızda yeni bir klasöre tamamen çıkarın.
2. `Baslat.cmd` dosyasını açın. Terminalde gösterilen `http://127.0.0.1:…/` adresini tarayıcıya yazın.
3. Belgeleri ekleyin. OCR önerilerini seçip kaynak kutularını özgün belge üzerinde kontrol edin.
4. Kronoloji önizlemesini onaylayın ve ZIP'i indirin. İndirilen dosyayı çıkarıp `kronoloji.html` dosyasını açın.

Windows x64 ve kurulu bir web tarayıcısı gerekir. Paket Python ve Node.js çalışma zamanlarını, OCR bağımlılıklarını ve yerel modeli içerir. Açtıktan sonra paket yöneticisi veya model indirme adımı gerekmez. Terminal penceresini kapatınca yerel uygulama durur. İnternete belge gönderen MCP istemcilerinde bu paketi kullanmayın.

Hibrit OCR için Microsoft Visual C++ v14 x64 çalışma zamanı gerekebilir. Bu bileşen eksikken uygulama yerel Tesseract ile devam eder ve geçişi kaynak bölümünde bildirir. Microsoft kurulum dosyasını gerekirse çevrimdışı kullanacağınız bilgisayara önceden taşıyın. [Microsoft Visual C++ v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)

## Yerel stdio MCP

Bir terminalde örnek kullanım:

    .\MCP.cmd --root "C:\Belgeler\Tuketici"

Bu komut stdio üzerinden bir MCP istemcisi tarafından başlatılmak içindir. İstemcide Windows kabuğu olarak `cmd.exe` kullanılabilir. Çalıştırılacak `MCP.cmd` dosyasının ve yerel belge klasörünün tam yollarını verin. Yalnız Tesseract için `TUKETICI_OCR=tesseract` ortam değişkenini kullanabilirsiniz.

## Lisanslar ve dosya doğrulama

Uygulamanın MIT lisansı `app/LICENSE` dosyasındadır. Python ve Node.js lisansları kendi çalışma zamanı klasörlerinde bulunur. Paket lisansları ve bildirimleri Python paket metaverisi ile npm paketleri içinde korunur. `BAGIMLILIKLAR.json` bu paketlerin sürümlerini ve bildirdikleri lisansları listeler.

- RapidOCR ve PaddleOCR ağırlıkları Apache 2.0 lisanslıdır. [Model lisansları](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md)
- Tesseract Türkçe dil verisinin kaynak lisansı Apache 2.0'dır. [Dil verisi lisansı](https://github.com/tesseract-ocr/tessdata_best/blob/main/LICENSE)

`DOSYA-SHA256.txt` paket içindeki dosyaların özetlerini listeler. Dağıtım ZIP'inin ayrı SHA‑256 özeti de teslim edilir.
