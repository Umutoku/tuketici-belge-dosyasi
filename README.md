# Tüketici Belge Dosyası

Fiş, fatura, servis fişi, yazışma ve ekran görüntülerinden kaynaklarıyla birlikte olay kronolojisi, tutar farkı ve numaralı ekler hazırlayan ücretsiz bir yerel araç. Türkçe tarayıcı arayüzü ve stdio MCP aynı Python motorunu kullanır. Türkçe OCR, belge işleme, hesaplama ve paketleme bilgisayarda yapılır. Çalışma sırasında hesap, bulut modeli, internet bağlantısı, ücretli API ve telemetri gerekmez.

## Windows'ta çalıştırma

Taşınabilir Windows x64 dağıtımını kullanıyorsanız ZIP'i çıkarıp `Baslat.cmd` dosyasını açın. Paketle gelen `BASLANGIC.md` dosyası stdio MCP ve sistem gereksinimlerini açıklar. Aşağıdaki adımlar kaynak koddan çalıştırmak içindir.

Python 3.11 veya üzerini ve Node.js 22 veya üzerini kurun. PowerShell'i bu klasörde açın ve şu komutları çalıştırın.

    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    npm ci --ignore-scripts --no-audit --no-fund
    .\.venv\Scripts\python.exe app.py

Terminalde yazan 127.0.0.1 adresini tarayıcıda açın. Arayüz kendi başına çalışır. Kapatmak için terminalde Ctrl+C tuşlarına basın. OCR motoru ve Türkçe dil verisi npm kurulumu sırasında alınır ve çalışma sırasında yerel dosyalardan yüklenir. Node.js uygulamanın ve MCP istemcisinin başlattığı süreçte PATH üzerinden bulunmalıdır.

Çevrimdışı kurulum için aynı Windows mimarisi ve Python sürümüyle bağlantılı bir ortamda wheel dosyalarını ve npm önbelleğini hazırlayın.

    py -3 -m pip download --only-binary=:all: --dest .\wheels -r requirements.txt
    npm ci --ignore-scripts --no-audit --no-fund --cache .\.npm-cache

wheels ve .npm-cache klasörlerini çevrimdışı bilgisayardaki proje klasörüne kopyalayın. Sanal ortamı oluşturduktan sonra aşağıdaki komutları çalıştırın.

    .\.venv\Scripts\python.exe -m pip install --no-index --find-links .\wheels -r requirements.txt
    npm ci --offline --ignore-scripts --no-audit --no-fund --cache .\.npm-cache

### Varsayılan hibrit OCR

Uygulama önce hibrit OCR'yi dener. RapidOCR tarih ve tutar adaylarını okur. Tesseract aynı değeri aynı fiziksel bölgede tek bir adayla eşleştirdiğinde kaynak kutusu daraltılır. RapidOCR'nin okuduğu değer, ibare, puan ve OCR satırı korunur. Eşleşme belirsizse RapidOCR kutusu kullanılır. Yerel model ya da RapidOCR kurulumu eksikse OCR otomatik olarak Tesseract ile sürer.

Temel kuruluma ek olarak hibrit bağımlılıklarını yükleyin ve Latin modelini bir yerel dosyaya indirin. Bu adım kurulum sırasında internet erişimi ister. Hibrit çalışma sırasında model ağdan alınmaz.

    .\.venv\Scripts\python.exe -m pip install -r requirements-hybrid.txt
    $model = Join-Path $PWD 'latin_PP-OCRv5_rec_mobile.onnx'
    Invoke-WebRequest 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx' -OutFile $model
    (Get-FileHash -LiteralPath $model -Algorithm SHA256).Hash

Beklenen SHA-256 değeri `b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a` şeklindedir. Çevrimdışı kurulum için `requirements-hybrid.txt` paketlerini de wheel klasörüne indirin ve doğrulanmış model dosyasını bilgisayara kopyalayın. [RapidOCR 3.9.2 model kaydı](https://github.com/RapidAI/RapidOCR/blob/v3.9.2/python/rapidocr/default_models.yaml)

    .\.venv\Scripts\python.exe app.py

Model varsayılan olarak uygulama klasöründeki `latin_PP-OCRv5_rec_mobile.onnx` dosyasından yüklenir. Model başka bir klasördeyse arayüzü veya MCP sunucusunu başlatmadan önce `TUKETICI_RAPIDOCR_MODEL` değişkenini tam dosya yoluna ayarlayın. Yalnız Tesseract ile çalışmak için `TUKETICI_OCR` değerini `tesseract` yapabilirsiniz.

Stdio için `mcp_server.py --root <belge-klasörü>` komutunu kullanın. `belge_tara` yanıtındaki `ocr_engine` alanı kullanılan akışı gösterir. Otomatik geçişte `ocr_fallback` değeri `rapidocr_unavailable` olur ve arayüz geçişi kaynak bölümünde gösterir. Hibrit adaylarda `region_engine` alanı kutuyu sağlayan motoru gösterir.

RapidOCR ve PaddleOCR ağırlıkları Apache 2.0, ONNX Runtime MIT lisanslıdır. [Model lisansları](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md) · [ONNX Runtime lisansı](https://github.com/microsoft/onnxruntime/blob/v1.23.2/LICENSE)

## Belge dosyası hazırlama

1. Özgün belgeleri seçin, türünü ve varsa belgenin nereden geldiğini kaydedin. Elinizde olmayan belgeleri beklenen dosya adıyla da ekleyebilirsiniz.
2. Bir dayanak seçin. Tarih veya TL tutarı adayını seçtiğinizde değer ve konumu doldurulur. OCR adaylarında kutu, tarihi ya da tutarı özgün görselde veya PDF’nin ilgili sayfasının görünümünde işaretler. “Düşük güven” uyarısını gördüğünüzde kutuyu kaynakla karşılaştırın. Gerekirse tarih veya tutar kutusunu düzeltin. İlk okuma, puan ve dayanak kayıtla birlikte kalır. Özgün sayfayı açmak için belge bağlantısını kullanın. Kaynak bölgesini elle girmek için önizlemede iki köşeye tıklayın veya yüzdeleri yazın. Yalnız sizin bildirdiğiniz bir olay için “Kullanıcı beyanı” seçin.
3. Aynı olayın birden fazla kaynağında aynı olay adını kullanın. Her kaynak için ayrı kayıt ekleyin. Tarihler farklıysa kronoloji hepsini gösterir. Varsa tutar farkı için iki kaydı seçin ve eksik girdileri yazın.
4. Önizlemeyi oluşturup kaynakları ve ekleri denetleyin. Onayladığınız sürüm için ZIP'i indirin. ZIP içindeki kronoloji.html dosyasını açmadan önce paketi çıkarın. HTML, özgün belgeleri ekler/ klasöründen açar. İşaretli PDF sayfalarının PNG görünümleri gorunumler/ klasörüne eklenir. Ekler içerik bakımından bayt düzeyinde korunur. Klasördeki adlarına ek numarası eklenir. HTML tarayıcıdan yazdırılabilir.
5. Çalışmaya daha sonra devam etmek için taslağı JSON olarak kaydedin. JSON dosyasında özgün belge baytları bulunmaz. Taslağı geri açınca belirtilen dosyaları yeniden seçin. SHA-256 özeti varsa yeniden eklenen dosyanın aynı içeriğe sahip olması gerekir.

Varsayılan OCR akışında kâğıdın sınırı algılanınca önce perspektif düzeltilir. Motor düzeltilmiş sayfada birden çok satıra yayılan kıvrım bulursa otomatik düzleştirmeyi de dener. Birleşik deneme düzeltilmiş okumayı temsil ettiğinde arayüz iki işlemi gösterir ve kaynak kutularını özgün sayfaya geri eşler.

Otomatik perspektif, kâğıdın sınırını bulamazsa **Köşeleri elle seç** düğmesini kullanın. PDF için düzeltilecek sayfayı seçin. Özgün görünümde sol üst, sağ üst, sağ alt ve sol alt köşeye sırayla tıklayın veya konumları yüzde olarak girin. **Köşelerle yeniden oku** seçilen bölgeyi düzleştirip OCR’yi yerel olarak çalıştırır. **Otomatik algılamaya dön** seçili sayfanın elle girilen köşelerini kaldırır. Taslağı kaydedip özgün dosyayı yeniden eklediğinizde kayıtlı köşeler tekrar uygulanır.

Otomatik kıvrım düzleştirmesi yetmezse **Metin satırlarını elle düzleştir** düğmesini kullanın. PDF’de ilgili sayfayı seçin. Üstten alta iki ila altı satır belirleyin. Aktif satırın harflerinin oturduğu çizgide soldan sağa en az üç nokta seçin. Yüzdeleri klavyeyle girmek için **Noktaları klavyeyle gir** bölümünü açın ve **Nokta ekle** düğmesini kullanın. **Düzleştir ve yeniden oku** yeni adayları gösterir. **Satır düzleştirmesini kaldır** seçimi kaldırır ve önceki OCR yoluna döner.

Aynı sayfada iki düzeltmeyi kullanmak için önce köşeleri kaydedin, ardından yine özgün görünümde satır noktalarını seçin. Noktalar dört köşenin içinde kalmalıdır. **Düzleştir ve yeniden oku** önce perspektifi, ardından satırları düzeltir. Arayüz sayfada iki ayarın birlikte kullanıldığını gösterir. Satır noktaları kaldırıldığında kayıtlı köşe seçimi uygulanmaya devam eder.

Köşeleri elle vermeden de **Metin satırlarını elle düzleştir** adımından başlayabilirsiniz. Motor sayfa köşelerini otomatik bulur ve noktalar düzeltilmiş sayfaya uygun biçimde taşınabiliyorsa iki işlemi birlikte dener. Otomatik köşeler bulunamazsa veya noktalar bulunan alanın dışında kalırsa, özgün görüntüye uygun olan satır noktalarıyla düzleştirme denenir. Elle kaydedilmiş köşeler varsa o seçim kullanılır.

Yalnız köşeleri elle seçtiğinizde **Köşelerle yeniden oku**, önce perspektifi düzeltir ve bu görünüm üzerinde otomatik satır düzleştirmesini dener. Motor, birden çok satıra yayılan kıvrımı algılarsa düzleştirilmiş okuma ile yalnız perspektif düzeltmeli okumayı değerlendirir. Düzleştirilmiş okuma öne çıktığında arayüz iki işlemin birlikte denendiğini gösterir. OCR kutuları, kullanılan düzleştirme ağı ve perspektif dönüşümü üzerinden özgün belgeye geri eşlenir.

Tarayıcı arayüzü tek çalışma dosyası için tasarlandı. Metaveri açık sayfada, yüklediğiniz özgünler yerel Python sürecinin belleğinde tutulur. Kapatmadan veya sayfayı yenilemeden önce taslağı indirin. Özgün kopyaları bellekten çıkarmak için uygulamayı durdurun. ZIP ve JSON yerel olarak kaydedilir ve kullanıcı metni veya belgesi içerebilir.

### Kaynak okuma yöntemi ve sınırlar

- PDF’nin yerleşik metin katmanı pypdf ile incelenir. Metin satırı numarası çıkarılan metindeki sıradır. PDF bağlantısı özgün belgedeki sayfayı hedefler ve varsa kaynak ibaresi yanında gösterilir. Satır düzeni PDF görüntüleyiciden farklı olabilir. UTF-8 TXT için sayfa 1 kullanılır.
- Adaylar YYYY-AA-GG ve GG.AA.YYYY biçimlerinde, ayrıca gün, ay ve yıl arasında eğik çizgi veya tire bulunan biçimlerde aranır. Aday tutarlar Türkçe ondalık virgülle iki hane ve TL, TRY veya ₺ ifadesi içerir. Kayıt ve hesap için tutar elle de girilebilir.
- PNG/JPG ve okunabilir metin katmanı bulunmayan PDF sayfaları, Türkçe Tesseract.js ile yerel olarak okunur. PDFium sayfayı görüntüye dönüştürür. OCR kutusu eşleşen sözcükleri kapsar. Arayüzdeki okuma puanı, işaretlenen sözcüklerin en düşük OCR puanıdır. Özgün belgeyi karşılaştırarak değeri onaylayın veya düzeltin. [Tesseract.js API](https://github.com/naptha/tesseract.js/blob/v7.0.0/docs/api.md) · [PDFium Python bağlayıcısı](https://pypi.org/project/pypdfium2/5.13.0/)
- OCR önce ham görüntüyü okur. Koyu zemindeki açık bir kâğıdın dört köşesi güvenilir biçimde bulunursa perspektifi düzeltir. Satırlar dikey görünüyorsa iki 90° dönüşü, ham OCR zayıfsa uygun sayfalarda 180° dönüşü dener. Yatay satırların hizasında yeterli iyileşme varsa ±10° içinde eğimi azaltır. Soluk baskı algılandığında ton aralığını genişletir ve ince boşlukları azaltır. Denemeler ağ bağlantısı kullanmadan geçici görüntülerde yapılır.
- Tesseract, otomatik okumada alan bulamadığında veya toplam eksik kaldığında seyrek metin bölümlemesini de dener. Çok soluk görüntülerde bu deneme gri tonlamayla yapılabilir. Hâlâ aday bulunamazsa seyrek ve açık zeminli sayfalarda ayrı metin bölgelerine yerel kontrast uygulanarak yeniden okunur. Bu bölgelerdeki kutular özgün sayfaya geri eşlenir. Termal fişteki `*37,00` gibi para birimi eksiz alanlar, `TOPLAM` veya `GENEL TOPLAM` etiketiyle aynı satırda ya da sağındaki hizalı OCR bloğunda bulunduğunda tutar adayı olur. [Tesseract.js sayfa bölümleme örneği](https://github.com/naptha/tesseract.js/blob/v7.0.0/docs/examples.md)
- Düşük güvenli servis veya onarım bedeli, özgün kutunun iki ayrı ölçekte okunmasıyla yeniden kontrol edilir. Tutar yalnızca iki okuma da en az 85/100 puanla aynı değeri verdiğinde güncellenir. Özgün kaynak kutusu ve varsa sayfa ve satır numaraları korunur.
- Birden çok metin satırı boyunca ortak bir kıvrım bulunursa OCR, sayfa genişliği boyunca satırların dikey kaymasını ölçer ve geçici bir düzleştirilmiş okuma dener. Kaynak kutusunun kenarları ters dönüşümle özgün taramaya taşınır. Karşılaştırma bölümünde “Kıvrım düzleştirmesi” görünür. Bu işlem, sayfa boyunca düzgün bir yönde bükülen metin satırlarını hedefler. Kat izi, keskin kırışıklık veya birden fazla yönde değişen kıvrımlar sonucu sınırlayabilir.
- Elle düzleştirme, işaretlenen her satırı ayrı izler ve satırlar arasındaki görüntüyü bu noktalara göre gerer. İşaretlenmeyen satırlar için aradaki kayma hesaplanır. Otomatik veya elle seçilen köşeler kullanıldığında motor noktaları perspektifi düzeltilmiş sayfaya taşır ve satırların sırasını orada denetler. OCR kutuları önce satır dönüşümünün, sonra perspektif dönüşümünün tersiyle özgün bölgeye taşınır. ZIP ekleri özgün dosyayı içerir.
- Otomatik okuma önceliği sırasıyla 85 ve üzeri puanlı aday sayısı, toplam aday sayısı, toplam aday puanı ve sözcük puanı ortalamasına göre belirlenir. Eşitlikte ham okuma gösterilir. Elle köşe seçiminde aday üreten düzeltilmiş okuma önce gösterilir. Arayüzde diğer sonucu karşılaştırma bölümünden seçebilirsiniz. Her okumanın kutusu dönüşümler ters sırada uygulanarak özgün görüntüye taşınır. PDF görünümü ve paket ekleri özgün belgeden oluşturulur.
- 85/100 altındaki OCR adayları düşük güvenli olarak işaretlenir. Bu eşik gözden geçirme içindir. Bir değerin puanı, doğru olma olasılığı olarak yorumlanmamalıdır. Elle düzeltilen değer hesaplarda ve kronolojide kullanılır. İlk değer, ilk OCR ibaresi, puanı ve özgün konumu önizlemede ve HTML’de görünür.
- Motor, toplam etiketiyle eşleşmiş düşük güvenli tutarın özgün bölgesini büyütüp yeniden okur. Yıldızlı tutarlar için tek sözcük, para birimli tutarlar için tek satır okuması kullanılır. İkinci okuma aynı tutarı beklenen biçimde ve daha yüksek puanla bulursa o puan kullanılır. Tutar, ibare, sayfa, satır ve özgün kaynak kutusu korunur.
- 85/100 ve üzeri, 90/100 altı puan alan bir tarih adayının özgün bölgesi dar bir kenar payıyla büyütülerek tek satır olarak yeniden okunur. İkinci okuma aynı tarihi daha yüksek puanla bulursa yalnızca puan güncellenir. Belgenin farklı bölgelerindeki aynı tarihler ayrı kaynak kutularıyla gösterilir.
- Düşük çözünürlük, yoğun bozulma ve el yazısı OCR okumalarını etkileyebilir. Otomatik perspektif düzeltmesi, köşeleri görünür ve arka plandan ayrılan kâğıtlarda devreye girer. PDF’de metin katmanı olan sayfalarda varsayılan olarak o katman kullanılır. Bir sayfaya elle köşe verilirse o sayfada OCR denenir. OCR çalışmadığında, metin okunamadığında ve şifreli veya bozuk PDF’de uyarı gösterilir.
- Aynı olay adı Türkçe büyük/küçük harf ve boşluk normalleştirmesinden sonra gruplandırılır. Farklı adlarla yazılan olayların ilişkisini kullanıcı kurar. Birden fazla tarih varsa olay en eski kayıt tarihine göre sıralanır. Tarihsiz olaylar sonda görünür.
- Tutar farkı ondalık aritmetik ile eksilen eksi çıkarılan olarak hesaplanır. Her iki girdi ve dayanak görünür. Girdisi eksik hesap işaretlenir. Sonuç kullanıcı tarafından tanımlanan aritmetik farktır.
- Otomatik inceleme sınırları dosya başına 12 MiB, ilk 100 PDF sayfası, belge başına en fazla 12 metinsiz PDF sayfası ve çalışma başına 20 özgün dosyadır. OCR görsellerinde uzun kenar en fazla 2.600 piksel olacak şekilde ölçeklenir.

## Resmî dayanaklar ve tasarım kararları

Kaynaklar 29 Kasım 2026 tarihinde kontrol edildi.

- Yönetmelik md. 11/2 ve 11/4, varsa ilgili delil belgelerinin başvuruya eşlik etmesini ve elektronik başvuruda sisteme yüklenmesini düzenler. Bu nedenle ZIP içinde bir ek dizini, özgün belgeler ve onları işaret eden kronoloji vardır. [Tüketici Hakem Heyetleri Yönetmeliği, RG 21.09.2022/31960](https://mugla.ticaret.gov.tr/tuketici-hakem-heyetleri-yonetmeligi)
- Md. 11/3 resmî başvuru için taraf bilgileri, konu, talep ve Türk lirası cinsinden uyuşmazlık değeri gibi alanlar öngörür. Md. 11/5 zorunlu bilgilerdeki eksiklik veya tutarsızlık için ek bilgi ya da belge istenmesini düzenler. Bu araç belge dosyası hazırlamaya odaklanır. Kimlik numarası için zorunlu alan, başvuru formu veya TÜBİS bağlantısı içermez. Aritmetik fark, başvurudaki uyuşmazlık değerini belirlemez. [Bakanlığın Tüketici Bilgi Rehberi](https://tuketici.ticaret.gov.tr/yayinlar/tuketici-bilgi-rehberi/tuketici-hakem-heyetleri-hakkinda-bilgilendirme)
- Md. 13, heyetin bilgi ve belge istemesini düzenler. Uygulamadaki eksik kayıtlar kullanıcının işaretlediği ihtiyaçları ve erişilemeyen kaynakları gösterir. Yönetmelikten otomatik bir zorunlu ek listesi çıkarılmaz. Fatura, servis fişi, ödeme evrakı, yazışma ve fotoğraf Bakanlığın verdiği belge örnekleri arasındadır. [Malatya Ticaret İl Müdürlüğü başvuru açıklaması](https://malatya.ticaret.gov.tr/yayinlar/basvurular/tuketici-basvuru)
- 6502 sayılı Kanunun md. 68’i başvuru şartlarını, md. 69’u bilgi ve belge isteme yetkisini düzenler. Bakanlık yıllık görev sınırını ayrıca duyurur. Araç görev, yetki, süre veya hukuki uygunluk kararı vermez. [6502 sayılı Kanun](https://tuketici.ticaret.gov.tr/data/6401f7ae13b876ad78bc841c/Kanun%20Son.pdf) · [Bakanlığın güncel bilgilendirme metni](https://ticaret.gov.tr/tuketici/tuketici-hakem-heyetleri/tuketici-hakem-heyetlerine-iliskin-bilgilendirme-metni)

### Açık kaynak ön araştırması

Ön araştırmadaki skraptt/tuketici-hakem-basvurusu ve lMelkorl/thhai-demo bağlantıları bu kontrolde açılamadı. LifeAdmin için de doğrulanabilir depo veya kapsam belgesi bulunamadı. Daha geniş Türkçe aramada özgün belgede kaynak bölgesi, çelişkili tarihler ve yerel onaylı ek arşivini birlikte sunan bir açık kaynak proje doğrulanamadı. Sonuç, açık webde erişilebilen kaynaklarla sınırlıdır. Bu sürüm bağımsız olarak yazıldı. [İlk depo bağlantısı](https://github.com/skraptt/tuketici-hakem-basvurusu) · [İkinci depo bağlantısı](https://github.com/lMelkorl/thhai-demo)

## Sürüm 1–5 JSON aktarımı

Örnek sürüm 1 sözleşmesi ve sentetik veri [examples/ornek-dosya-v1.json](examples/ornek-dosya-v1.json) dosyasında. Kök nesnede version değeri 1–5 arasında, title boş olmayan bir metindir. documents, findings, differences ve missing dizileri isteğe bağlıdır ve varsayılan değerleri boş dizidir. Bilinmeyen alanlar ve sürümler açıklamalı hata verir.

| Alan | Sürüm 1 |
| --- | --- |
| documents | id, name, type ve isteğe bağlı origin ile küçük harfli sha256. Türler Fiş, Fatura, Servis fişi, Yazışma, Ekran görüntüsü, Diğer. |
| findings | id, event, source ve date (YYYY-AA-GG), amount (binlik ayırıcısız TL ondalık dizesi), note alanlarından en az biri. |
| findings.source | kind değeri statement ise kaynak kullanıcı beyanıdır. kind değeri document ise document bir belge kimliğidir. PDF/TXT için page birden başlar ve line veya quote gerekir. Görselde region sırası sol, üst, genişlik, yükseklik şeklindedir ve 0–1 arasındadır. Görselde quote isteğe bağlıdır. |
| differences | label, left, right. Son iki alan bulgu kimlikleridir. |
| missing | Eksik belge veya bilgi açıklamalarından oluşan metin dizisi. |

Kimlikler en fazla 64 ASCII harf, rakam, alt çizgi ve tire içerir. name dosya adıdır. URL ya da yol içermez. İlerideki internet faturası aracı bir bulguyu date veya amount olarak, dayanak belgeyi ayrı documents kaydı olarak verebilir. Kullanıcı aynı verileri arayüzden elle girebilir. İçe aktarma yeni bir taslak açar. Tüm belge eşleştirmeleri yerel olarak yapılır.

Sürüm 2, PDF dayanağında page ile birlikte region kabul eder. method alanı ocr değerini aldığında region gerekir. Bölge, görüntülenen sayfa ya da görselin sol üst köşesine göre ölçülür. PDF OCR satırı sayfa içindeki okuma sırasını ifade eder.

Sürüm 3, ilk OCR okumasını findings.source.ocr nesnesinde saklar. Bu nesne field (date veya amount), value (ilk okunan değer), quote (ilk OCR ibaresi) ve confidence (0–100 arası puan) içerir. Dayanakta method değeri ocr ve region bulunmalıdır. Düzeltme için üstteki bulgunun date veya amount değeri değiştirilir. Önizlemedeki low_confidence ve corrected durumları motor tarafından hesaplanır. Eski taslaklardaki OCR puanı ve ilk okuma alanları yeni bir aday seçildiğinde kaydedilebilir.

Sürüm 4, documents kayıtlarında isteğe bağlı manual_perspective dizisini ekler. Her girişte page ve corners bulunur. PNG/JPG için page 1, PDF için özgün sayfa numarasıdır. corners dizisinde sol üst, sağ üst, sağ alt, sol alt sırasıyla dört adet [x, y] çifti bulunur. Koordinatlar özgün görünümün sol üstüne göre 0–1 aralığındadır ve geçerli bir dışbükey alan oluşturmalıdır. Belge başına ilk 100 PDF sayfasından en fazla 12 sayfa seçilebilir. Elle seçilen sayfalar OCR kotasında önceliklidir. Arayüz sürüm 1–3 taslaklarını da açar.

Sürüm 5, documents kayıtlarında isteğe bağlı manual_dewarp dizisini ekler. Her girişte page ve lines bulunur. lines, yukarıdan aşağıya sıralı iki ila altı satır içerir. Her satır, soldan sağa sıralı 3–10 adet [x, y] noktası içerir ve sayfa genişliğinin en az dörtte birini kapsar. Noktalar özgün görüntüye göre 0–1 aralığındadır. Satırlar birbirini kesmemelidir. PNG/JPG için page 1, PDF için özgün sayfa numarasıdır. Köşe ve satır seçimleri, belge başına 12 farklı sayfalık ortak sınırı kullanır. Özgün dosyayı yeniden eklediğinizde satır noktaları tekrar uygulanır. Arayüz sürüm 1–4 taslaklarını da açar.

## Yerel stdio MCP

Bu sunucuyu **dosyaları, belge metnini veya araç yanıtlarını buluta gönderen bir istemciye bağlamayın**. stdio bağlantısı yereldir. İstemci araç girdilerini ve yanıtlarını başka bir yere aktarabilir. İstemciden emin değilseniz tarayıcı arayüzünü kullanın.

Ayrı bir yerel klasöre sadece incelemek istediğiniz dosyaları koyun. Örnek başlatma komutu, çalışma alanını sentetik belgelerle sınırlar.

    .\.venv\Scripts\python.exe mcp_server.py --root .\examples

İstemciye Python yürütülebilir dosyasının, mcp_server.py betiğinin ve --root dizininin mutlak yollarını verin. stdio sunucusu 2025-11-25 başlatma akışını, ayrıca 2025-06-18 ve 2025-03-26 sürüm pazarlığını destekler. Sunucu stdout üzerinde yalnız satır bazlı JSON-RPC yazar. [MCP stdio tanımı](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

- belge_tara, izinli kök klasördeki belirtilen ada ait tarih/tutar adaylarını ve kaynak konumlarını döndürür. OCR adayında method, region, confidence ve low_confidence bulunur. Taranmış PDF için page ve line da döndürülür. İlk okumayı saklamak için case sürümünü 3 yapın ve konumla birlikte findings.source.ocr nesnesini doldurun.
- Ön işleme yapıldığında belge_tara yanıtındaki ocr_comparisons, sayfayı (tek görselde null), uygulanan yön dönüşünü (rotation_degrees), perspektif düzeltmesini (perspective), küçük eğim düzeltmesini (deskew_degrees) ve kontrast işlemini (contrast) bildirir. Açılar saat yönünün tersini pozitif sayar. preferred alanı, o sayfanın candidates listesindeki okumasını belirtir (baseline veya processed). Diğer okumadaki adaylar alternate_candidates içindedir. Her iki listedeki region özgün belgeye göredir.
- Seyrek metin okuması tercih edildiğinde ilgili OCR karşılaştırmasında `segmentation: "sparse"` alanı bulunur.
- Karşılaştırmadaki düzeltilmiş okumada kıvrım düzleştirmesi kullanıldıysa dewarp true olur. dewarp_fraction, sayfa yüksekliğine oranla tahmin edilen kenar eğrisini bildirir. Pozitif değer kenarların merkeze göre aşağı, negatif değer yukarı kaydığını gösterir.
- belge_tara isteğe bağlı manual_dewarp dizisini kabul eder. Elle satır seçimi kullanıldığında karşılaştırmada dewarp_source değeri manual olur. Aynı seçimin inceleme ve paketlemede de uygulanması için diziyi sürüm 5 case içindeki ilgili documents kaydına ekleyin. region, her okumada özgün belge koordinatlarıdır.
- belge_tara isteğe bağlı manual_perspective dizisini kabul eder. Elle seçim uygulanınca karşılaştırmada perspective_source değeri manual olur. Aynı seçimin inceleme ve paketlemede de uygulanması için diziyi sürüm 4 case içindeki ilgili documents kaydına ekleyin.
- İki dizide aynı page değeri varsa birlikte uygulanırlar. İki ayarı içeren case için sürüm 5 kullanılır. Başarılı birleşik denemede hem perspective_source hem de dewarp_source manual olur. Noktalar seçili dört köşenin dışında kalırsa istek reddedilir ve kaydedilmiş ayarlar korunur.
- Yalnız manual_dewarp verildiğinde tarama sayfa köşelerini otomatik arar. Birleşik denemede perspective_source automatic, dewarp_source manual olur. Otomatik köşeler taslağa elle seçim olarak yazılmaz. Özgün dosya yeniden eklendiğinde motor köşeleri tekrar bulur ve kayıtlı satır noktalarıyla birlikte dener.
- Yalnız manual_perspective verildiğinde motor köşelerle düzeltilmiş görünümde otomatik satır düzleştirmesi dener. Birleşik okumanın karşılaştırmasında perspective_source manual ve dewarp_source automatic olur. Sürüm 4 taslağı köşeleri saklar. Özgün dosya yeniden eklendiğinde motor satırları tekrar değerlendirir.
- Elle düzeltme parametresi verilmediğinde iki işlemin birlikte uygulandığı karşılaştırmada `perspective_source` ve `dewarp_source` değeri `automatic` olur. `preferred`, kronolojiye alınabilen adayların ham veya düzeltilmiş okumadan geldiğini gösterir. Kaynak koordinatları özgün dosyanın ilgili sayfasına göredir.
- dosya_incele, case nesnesinin kanıt ve ek önizlemesini review_id ile döndürür. Yalnız kökteki belgeleri arar. Dosya adları JSON içindeki adlarla aynı olmalıdır.
- paket_yaz için istemci önce önizlemeyi göstermeli ve kullanıcıdan açık onay almalıdır. case, review_id, confirmed ve filename alanlarını alır, dosyayı aynı kökte yeni bir adla yazar. Ad varsa veya önizleme verisi değiştiyse hata döner. Araçtaki confirmed alanı istemcinin ilettiği kullanıcı onayıdır.

## Sentetik belgeler ve doğrulama

examples/ içindeki iki sayfalı PDF fatura, PNG sipariş ekranı, TXT servis fişi, TXT yazışma ve sürüm 1 JSON bu proje için oluşturuldu. Örnekte fatura ile sipariş ekranı farklı satış tarihleri verir. Fatura ve servis tutarı arasındaki aritmetik fark 300,00 TL’dir. Örnek taslağı açınca dört dosya için “Özgün dosyayı ekle” düğmelerini kullanın. Beklenen ödeme dekontu eksik girdi örneğidir.

OCR denemesi için ornek-siparis.png dosyasında 13.11.2026 tarihini seçin. ornek-taranmis.pdf dosyasının ikinci sayfasında 20.11.2026 teslim tarihi ve 875,00 TL servis tutarı görüntü içinde yer alır. İlk sayfa PDF metin katmanını denemek için eklenmiştir.

Tarayıcı ve gerçek stdio testleri aşağıdaki sentetik taramaları karşılaştırır. Puanlar 100 üzerinden OCR okuma puanlarıdır.

| Sentetik dayanak | Ham tarih ve puan | Ön işleme sonrası tarih ve puan |
| --- | --- | --- |
| ornek-egik-tarama.png | 20.11.2026 · 26 | 20.11.2026 · 95 |
| ornek-soluk-tarama.pdf, sayfa 2 | 20.11.2028 · 38 | 20.11.2026 · 48 (düşük güven) |
| ornek-yan-tarama.png | Tarih veya tutar adayı bulunmadı | 24.11.2026 · 96 ve 1.275,00 TL · 95 |
| ornek-perspektif-tarama.pdf, sayfa 2 | 1.275,00 TL · 95, tarih adayı bulunmadı | 24.11.2026 · 96 ve 1.275,00 TL · 96 |
| ornek-kivrimli-tarama.png | 1.450,00 TL · 32, tarih adayı bulunmadı | 27.11.2026 · 96 ve 1.450,00 TL · 96 |
| ornek-kivrimli-tarama.pdf, sayfa 2 | 1.450,00 TL · 79, tarih adayı bulunmadı | 27.11.2026 · 96 ve 1.450,00 TL · 96 |

Testler döndürülmüş ve perspektifli okumaların kutularını özgün PNG’de ve PDF’nin ikinci sayfasında doğrular. Soluk örnekte ham OCR tarihinin elle düzeltilmesi ve ZIP’teki özgün eklerin bayt düzeyinde korunması da sınanır.

Kıvrımlı PNG ve PDF zıt yönlerde bükülmüş metin içerir. Tarayıcı ve stdio testleri ham tutar puanlarını, düzleştirmeden sonra okunan tarihi, özgün tarih kutusunu ve ZIP’teki özgün ekleri doğrular.

ornek-elle-kose.png ve ornek-elle-kose.pdf açık zemin üzerinde perspektifi bozuk sentetik örneklerdir. PDF’nin ikinci sayfasında otomatik tarama tarih veya tutar adayı bulmaz. Elle köşe seçimi 25.11.2026 ve 1.275,00 TL’yi okur. Tarayıcı testi hem fareyle hem klavyeyle seçim yapar, taslağı yeniden açar ve özgün işareti kontrol eder. Stdio testi aynı PDF’de köşe sırasını, özgün sayfa konumunu ve arşivdeki PDF baytlarını doğrular.

ornek-elle-satir.png ve ornek-elle-satir.pdf, satırları farklı yönlere dalgalanan sentetik örneklerdir. Otomatik OCR iki örnekte de tarih veya tutar bulmaz. Üç satıra yedişer nokta yerleştirildiğinde 28.11.2026 ve 1.825,00 TL okunur. Tarayıcı ve gerçek stdio testleri kaynak kutusunun özgün alanı kapsadığını, PDF’nin ikinci sayfasının açıldığını ve arşivdeki iki ekin özgün dosyalarla eşleştiğini doğrular.

[Birleşik düzeltme örnek taslağı](examples/ornek-birlesik-v5.json), ornek-birlesik-tarama.png ve ornek-birlesik-tarama.pdf için köşe ve satır seçimlerini içerir. Taslağı açıp özgün dosyaları ekleyerek aynı seçimi yeniden uygulayabilirsiniz. PNG’de iki işlem ayrı ayrı tarih veya tutar adayı bulmaz. PDF’de yalnız satır düzleştirmesi tarihi bulur. Birleşik işlemde iki belgede de 28.11.2026 ve 1.825,00 TL okunur. PDF tutarı düşük güvenli kalır. Tarayıcı ve stdio testleri iki seçimin uygulanmasını ve kutuların özgün görünüme dönmesini sınar.

[Otomatik köşe ve elle satır örnek taslağı](examples/ornek-oto-kose-satir-v5.json), koyu zeminli ornek-oto-kose-satir.png ve ornek-oto-kose-satir.pdf için satır noktalarını içerir. Otomatik tarama tek başına bu iki örnekte tarih veya tutar bulmaz. Satır noktalarıyla birlikte iki belgede de 28.11.2026 ve 1.825,00 TL okunur. PNG tutarı düşük güvenli kalır. Tarayıcı ve gerçek stdio testleri özgün tarih bölgesini, PDF’nin ikinci sayfasına bağlantıyı ve ZIP eklerinin özgün dosyalarla eşleşmesini doğrular.

[Elle köşe ve otomatik satır örnek taslağı](examples/ornek-elle-kose-oto-satir-v4.json), açık zeminli ornek-elle-kose-oto-satir.png ve ornek-elle-kose-oto-satir.pdf için köşeleri içerir. Otomatik tarama bu iki örnekte tarih veya tutar bulmaz. Köşeler kaydedildikten sonra otomatik satır düzleştirmesiyle iki belgede de 27.11.2026 ve 1.450,00 TL okunur. Kaynak kutuları özgün belgelerdeki tarihi kapsar.

[Otomatik düzeltme PNG örneği](examples/ornek-oto-kose-oto-satir.png) ve [PDF örneği](examples/ornek-oto-kose-oto-satir.pdf), koyu zemin üzerindeki perspektifi bozuk ve kıvrımlı bir servis kaydını gösterir. Ham OCR iki dosyada da tarih veya tutar bulmaz. Birleşik otomatik işlem PNG’de ve PDF’nin ikinci sayfasında 27.11.2026 ve 1.450,00 TL’yi bulur. Her iki tutar düşük güvenli işaretlenir. Tarayıcı ve stdio testleri özgün tarih ve tutar bölgelerini doğrular.

Çekirdek ve gerçek stdio alt süreç testi şu komutla çalışır.

    .\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

MCP kullanılmadan tarayıcı akışı için Playwright ile `tests/browser.cjs` çalıştırılabilir. Odaklı test için `node tests/browser.cjs --auto-corners-auto-lines` veya `node tests/browser.cjs --manual-corners-auto-lines` komutunu kullanın. İsteğe bağlı PYTHON ve CHROME ortam değişkenleri yerel yürütülebilir dosyaları seçer. Playwright uygulamanın çalışma bağımlılığı değildir. Doğrulama sentetik belgelerle yapılmıştır.

## Lisans

Kod, arayüz, MCP, testler ve sentetik örnekler [MIT](LICENSE) lisanslıdır.

- pypdf BSD-3-Clause, Pillow MIT-CMU, pypdfium2 BSD-3-Clause veya Apache-2.0 lisanslıdır. pypdfium2 wheel paketleri PDFium ve üçüncü taraf bileşenlerinin lisanslarını içerir. [pypdf](https://pypi.org/project/pypdf/6.21.4/) · [Pillow](https://pypi.org/project/pillow/13.0.0/) · [pypdfium2](https://pypi.org/project/pypdfium2/5.13.0/)
- Tesseract.js ve tesseract.js-core Apache-2.0 lisanslıdır. Türkçe npm paketinin meta verisi MIT, Tesseract dil verisinin kaynak lisansı Apache-2.0’dır. Kilitli npm paketlerinin bildirdiği lisanslar MIT, Apache-2.0 ve BSD-2-Clause kapsamındadır. [Motor](https://github.com/naptha/tesseract.js/blob/v7.0.0/LICENSE.md) · [Türkçe paket](https://www.npmjs.com/package/@tesseract.js-data/tur) · [Dil verisinin kaynağı](https://github.com/naptha/tessdata)
- Python çalışma ortamı PSF lisanslıdır. Playwright, tarayıcı testi için isteğe bağlı Apache-2.0 bağımlılığıdır. [Python](https://docs.python.org/3/license.html) · [Playwright](https://github.com/microsoft/playwright/blob/main/LICENSE)

