# MiniMail | پروژهٔ کامل شبکه‌های کامپیوتری

این نسخه ادامهٔ مستقیم پروژهٔ نفر اول و دوم است و منطق CLI، پیوست باینری و ابزار آزمون بخش چهارم PDF به آن اضافه شده است.

**وضعیت واقعی اعتبارسنجی:** اجرای کد با Python 3.12.16، هر ۳۱ تست خودکار
(۱۲ تست بخش اول، ۸ تست بخش دوم و ۱۱ تست پیوست/کلاینت)، ارسال متنی در تمام مسیرها،
انتقال یک MiB در هر شش جهت میان سه دامنه با برنامهٔ اصلی مرجع و برابری SHA-256 موفق بود.
Docker engine و مجوز raw packet/netem در محیط تهیهٔ این ZIP در دسترس نبودند؛
بنابراین capture واقعی PCAP، زمان انتقال تحت loss=1% و اجرای Compose هنوز باید
روی سیستم دارای Docker انجام شود. ابزار اجرای خودکار همهٔ آن‌ها در همین پروژه آماده است.
به گزارش و COMPLIANCE.md مراجعه کنید.

## ۱. ساختار

```text
minimail/
  docker-compose.yml            # سه دامنه و DNS؛ کلاینت Docker اختیاری
  zones.txt                     # MX/A مطابق RFC 1035
  mailserver/                   # پروتکل، ذخیره، ارسال، DNS، پیوست
  nameserver/                   # UDP DNS واقعی
  client/                       # API + CLI + Dockerfile
  tests/                        # آزمون‌ها و ابزار آزمایش واقعی
  results/
    results.csv                 # اندازه، زمان، hash و نتیجهٔ واقعی
    network-report.pdf          # گزارش ۲ صفحه‌ای و بخش‌های pending مشخص‌شده
    part1/                      # شواهد اولیه عضو ۱
    part2/                      # شواهد اولیه عضو ۲
    final/                      # تست‌های نسخه تکمیل شده
    docker/                     # در اجرای بخش ۴ ساخته می‌شود: pcap و logs
  COMPLIANCE.md                 # تطبیق دقیق PDF با کد و شاهد
  README.part1.md               # مستند تاریخی عضو ۱
  README.member2.md             # مستند تاریخی عضو ۲
```

فایل رسمی `minimail-reference-1.0.tar.gz` که درس جداگانه ارائه کرده است
کنار پروژه نگه داشته شود؛ برای جلوگیری از تکرار فایل حجیم در مخزن، در ZIP کپی نشده است.

## ۲. اجرای کامل در Docker

Python 3.12 (برای CLI روی میزبان) و Docker Desktop یا Docker Engine + Compose v2 لازم است.
از ریشهٔ مخزن، پس از بارگذاری تصویر رسمی:

```bash
docker load -i ../minimail-reference-1.0.tar.gz
docker image ls minimail-reference
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
docker compose logs --tail=30
```

پورت‌ها و شبکه مطابق PDF:

| سرویس | IP داخلی | پورت داخلی | پورت میزبان |
|---|---|---|---|
| mail-a | 10.0.0.2 | 2525/TCP | 127.0.0.1:2525 |
| mail-b | 10.0.0.3 | 2525/TCP | 127.0.0.1:2526 |
| reference | 10.0.0.4 | 2525/TCP | 127.0.0.1:2527 |
| nameserver | 10.0.0.5 | 53/UDP | 127.0.0.1:5353 |

مرجع image رسمی linux/amd64 است؛ Compose پلتفرم را مشخص کرده است. روی Mac Apple Silicon
Docker Desktop باید امکان شبیه‌سازی amd64 را داشته باشد. کانتینرهای زیربنایی می‌توانند native باشند.
اگر subnet در سیستم شما اشغال است، IPهای Compose، NAME_SERVER و رکوردهای A در zones.txt
باید هم‌زمان اصلاح شوند. پس از تغییر zone، nameserver را restart کنید.
مرجع حساب‌های `carol:carol-pass` و `dave:dave-pass` دارد.
هر سرویس ایمیل volume مستقل دارد و با توقف/اجرای مجدد داده‌ها باقی می‌مانند.

### بررسی DNS

```bash
dig @127.0.0.1 -p 5353 b.test MX
dig @127.0.0.1 -p 5353 mail.b.test A
dig @127.0.0.1 -p 5353 unknown.test MX
```

انتظار: MX با preference=10 و TTL=30، آدرس 10.0.0.3، و NXDOMAIN.
سرور مبدأ پاسخ مثبت MX و A را مستقل تا TTL ذخیره می‌کند؛ برای DNS ساکت یک تلاش
به اضافه سه retry یک‌ثانیه‌ای انجام می‌شود. در تحویل ایمیل نه صف وجود دارد، نه RELAY خودکار مجدد.

## ۳. استفاده از کلاینت کامل

از ریشه مخزن، دستورها را در Terminal اجرا کنید. در هر فرمان رمز درخواست می‌شود،
یا آن را در متغیر محیطی MINIMAIL_PASSWORD برای تست غیرتعاملی تنظیم کنید.

ثبت نام روی دو سرور:

```bash
python3 -m client --port 2525 --user alice register
python3 -m client --port 2526 --user bob register
python3 -m client --port 2525 --user alice login
```

ارسال متن و فایل:

```bash
python3 -m client --port 2525 --user alice send --to bob@b.test --subject "Text" --body "سلام"
python3 -m client --port 2525 --user alice send --to bob@b.test --subject "File" --body "Binary" --attach /path/to/file.bin
```

برای چند پیوست، `--attach` را چند بار تکرار کنید. برای متن چندخطی، از
`--body-file message.txt` استفاده کنید. کلاینت UUID پیام را **قبل از ارسال** چاپ می‌کند.
اگر پاسخ 451 یا قطع اتصال دیدید، همان متن و همان فایل‌ها را با همان UUID دستی تکرار کنید:

```bash
python3 -m client --port 2525 --user alice send --to bob@b.test --subject "File" --body "Binary" --attach /path/to/file.bin --msg-id UUID_FROM_PREVIOUS_ATTEMPT
```

صندوق و دانلود:

```bash
python3 -m client --port 2526 --user bob list
python3 -m client --port 2526 --user bob fetch UUID_FROM_LIST --output downloads
python3 -m client --port 2526 --user bob delete UUID_FROM_LIST
```

هر FETCH موفق متن و metadata پیوست‌ها را نمایش می‌دهد و بایت‌های فایل را همان اتصال
دریافت می‌کند. فایل‌ها پس از تأیید همهٔ هش‌ها در یک زیرپوشهٔ یکتا با نام اصلی
(پوشهٔ شماره‌دار در صورت وجود چند فایل) منتشر می‌شوند تا فایل قبلی overwrite نشود.
خرابی hash/دریافت ناقص هیچ فایل ناتمامی منتشر نمی‌کند.

حالت تعاملی:

```bash
python3 -m client --port 2525 --user alice shell
```

در prompt کلاینت از `help`، `list`، `send --to ... --subject ... --body ... --attach ...`،
`fetch UUID`، `delete UUID` و `quit` استفاده کنید.
برای جلوگیری از قطع‌شدن نشست هنگام فکرکردن کاربر، هر فرمان در shell اتصال تازه،
LOGIN و QUIT خودش را دارد. خروج از shell نیز با quit انجام می‌شود.

کلاینت Docker (اختیاری؛ سرویس ابزار در profile tools است و با up معمولی اجرا نمی‌شود):

```bash
docker compose --profile tools build client
docker compose run --rm client --host mail-a --port 2525 --user alice list
```

اگر می‌خواهید فایل میزبان را با کلاینت کانتینری انتقال دهید، پوشهٔ فایل‌ها را به کانتینر
mount کنید؛ مثلاً `docker compose run --rm -v "$PWD/data/client:/files" client ...`.
فایل‌های runtime را در مخزن commit نکنید.

## ۴. تست‌ها

### ۴.۱. رگرسیون و واحد/یکپارچگی روی سوکت واقعی

```bash
python3 -m unittest tests.test_part1 -v
python3 -m unittest tests.test_part2 -v
python3 -m unittest tests.test_part3 -v
```

انتظار ۱۲ + ۸ + ۱۱ تست و OK. در محیط Linux سوکت‌های تست روی loopbackهای مجزا هستند.
در سیستم‌عامل‌های دیگر بهتر است آن‌ها را در کانتینر موقت Linux اجرا کنید:

```bash
docker run --rm -v "$PWD:/work" -w /work \
  "$(docker compose images -q mail-a)" \
  python -m unittest discover -s tests -v
```

این تست‌ها DB موقت را خودشان ایجاد و پاک می‌کنند؛ به سرویس‌های اصلی دست نمی‌زنند.

### ۴.۲. ارتباط واقعی با کانتینرهای بالا

```bash
python3 -m tests.demo_part1
python3 -m tests.demo_part1 --port 2526 --domain b.test
python3 -m tests.demo_part2 --reference
python3 -m tests.demo_full --reference --condition docker_interop
```

- demo_part2: شش جهت متن، چهار سناریوی خطای مرجع، در مجموع ۱۰ PASS.
- demo_full: شش انتقال واقعی 1 MiB، SEND/FETCH، اندازه و hash، خوانده‌شدن و حذف. گزینهٔ --verify-duplicates تکرار همان پیوست پس از DELETE و تعارض UUID را هم بررسی می‌کند.
  فایل آزمایشی به‌صورت deterministic تولید و پس از تست پاک می‌شود؛ CSV داده‌های واقعی را ثبت می‌کند.
- برای یک مسیر، مثلاً a→b: `python3 -m tests.demo_full --route ab --condition docker_normal`.

### ۴.۳. اجرای مرجع بدون Docker (بازتولید شواهد این ZIP)

نیاز به Python 3.12 و Linux در محیط آزمایشگاهی ایزوله، پورت‌های 2525،2527،5353 آزاد:

```bash
python3.12 -m tests.run_reference_local ../minimail-reference-1.0.tar.gz
```

فقط برنامهٔ رسمی از image در temp استخراج می‌شود و بدون تغییر اجرا می‌شود.
TCP adapter خام مقصد c روی 127.0.0.4:2525 را به مرجع 2527 وصل می‌کند.
DNS روی UDP 5353 و هر سه سرور واقعی روی loopback اجرا می‌شوند. این آزمون، Docker/netem نیست.
لاگ‌های موجود در results/final نتیجهٔ همین اجرای واقعی هستند.

## ۵. آزمایش بخش چهارم PDF با Docker و PCAP (گام ضروری قبل از تحویل رسمی)

برای گزارش PDF فقط ReportLab لازم است (هیچ وابستگی پایتونی برای سرورها یا CLI وجود ندارد):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-report.txt
docker compose up --build -d
python -m tests.run_docker_experiment
```

قبل از اجرا مطمئن شوید کانتینرهای این پروژه **محیط آزمایشگاهی اختصاصی** هستند؛
این اسکریپت mail-a و mail-b را restart می‌کند، با کاربران مصنوعی تست می‌کند و برای آزمون
قطع ارتباط عمداً mail-b را در میان انتقال خاموش و دوباره فعال می‌کند.
از حساب و فایل واقعی شخصی استفاده نکنید؛ PCAP پروتکل آزمایشگاهی رمزنگاری‌نشده را ضبط می‌کند.

مراحل خودکار اسکریپت:
1. بررسی تمام مسیرهای متنی و پیوست میان هر سه دامنه و ثبت نتایج.
2. پاک‌شدن کش DNS با restart، ضبط TCP/UDP واقعی در eth0 کانتینر mail-a با tcpdump،
   انتقال یک MiB بدون netem و بررسی SHA-256.
3. اعمال `tc qdisc add dev eth0 root netem delay 10ms loss 1%` روی egress هر دو سرور
   خودمان، نه reference؛ انتقال همان فایل و اندازه‌گیری زمان.
4. کشف شمارهٔ بسته‌های SYN/SYN-ACK/ACK، DNS query/response و TCP retransmission
   با tshark روی همان PCAP؛ در صورت عدم مشاهده نمونه retransmission تا ۳ بار آزمایش loss انجام می‌شود.
5. محدود کردن موقت سرعت خروجی میل‌آ به منظور مشاهدهٔ فایل ناقص داخل staging مقصد،
   خاموش‌کردن واقعی مقصد در همان زمان، بررسی 451، عدم ثبت ایمیل و پاکسازی با restart.
6. حذف netem در finally، ذخیرهٔ capture، CSV و لاگ‌ها و بازسازی گزارش PDF
   از اندازه‌گیری‌های واقعی.

فایل‌های خروجی:
- `results/results.csv`: اندازه (بایت)، زمان end-to-end و زمان SEND/FETCH، UUID،
  SHA-256 مبدأ و مقصد، نتیجه و علت خطا. run_id آزمایش Docker با نام PCAP منطبق است.
- `results/docker/*.pcap`: capture واقعی هر بار اجرا.
- `results/docker/packet-evidence.csv`: شماره فریم، tcp.stream، IPها و اطلاعات بسته.
- `results/docker/*-qdisc.txt`: وضعیت واقعی ترافیک egress در هر آزمایش.
- `results/docker/*-transfer.log`، `docker-disconnect.log` و `docker-server.log`.
- `results/network-report.pdf`: حداکثر سه صفحه، با جدول مقایسه و شماره واقعی بسته‌ها.

اگر eth0 نام دیگری دارد:

```bash
docker compose exec mail-a ip addr
docker compose exec mail-b ip addr
python -m tests.run_docker_experiment --interface-a eth0 --interface-b eth0
```

در Wireshark، PCAP را باز کنید و برای فریم گزارش از `frame.number == N` یا
`tcp.stream == N` استفاده کنید. فیلترهای `dns` و
`tcp.analysis.retransmission || tcp.analysis.fast_retransmission` مرور شواهد را آسان می‌کنند.

**اگر اسکریپت با خطا متوقف شد یا دستی Ctrl-C زد‌ه شد**، وضعیت کانتینرها و qdisc را بررسی
و در صورت باقی‌ماندن netem آزمایش خودتان آن را حذف کنید:

```bash
docker compose start mail-b
docker compose exec mail-a tc qdisc show dev eth0
docker compose exec mail-b tc qdisc show dev eth0
# فقط اگر netem آزمایشی هنوز وجود دارد:
docker compose exec mail-a tc qdisc del dev eth0 root
docker compose exec mail-b tc qdisc del dev eth0 root
```

اگر فقط گزارش را بازسازی می‌کنید: `python -m tests.build_report`.
نتایج محلی موجود عمداً با condition=local_loopback_no_netem مشخص شده‌اند.
هیچ زمان loss یا شماره بسته جعلی در فایل موجود نیست.

## ۶. معماری و قرارداد

- TCP: چهار بایت unsigned big-endian طول JSON و سپس UTF-8؛ حداکثر 1 MiB.
  فقط بایت پیوست استثناست و دقیقاً size بایت بدون فریم منتقل می‌شود.
- REGISTER/LOGIN/QUIT و LIST/SEND/FETCH/DELETE با اعتبارسنجی نقش نشست.
  رمز PBKDF2-HMAC-SHA256 همراه salt مستقل، DB SQLite، مالکیت صندوق،
  concurrent threads و تراکنش اتمیک برای duplicate.
- SEND داخل دامنه مستقیم؛ بین دامنه: MX سپس A، TCP تازه روی 2525،
  HELLO، RELAY، تبدیل پاسخ 250 به SEND 200؛ خطای موقت 451 و دائمی 550.
- برای SEND و RELAY دارای فایل: بررسی metadata و گیرندهٔ محلی، 202،
  دریافت عدد دقیق raw bytes هر فایل در temp، SHA-256، سپس ذخیره یا forward.
  hash خراب همه بایت‌های بقیه فایل‌ها را تخلیه می‌کند، پاسخ 451 می‌دهد و نشست باز می‌ماند.
  EOF/timeout دریافت ناقص نشست را می‌بندد، msg_id و علت را log و temp را پاک می‌کند.
- FETCH 200 ابتدا JSON، بلافاصله دادهٔ خام. کلاینت با temp و بررسی hash، فقط فایل‌های
  کامل را منتشر می‌کند. فایل ناقص در صندوق ظاهر نمی‌شود.
- DB مالک هر صندوق مستقل است. شمارهٔ UUID canonical و نام فایل بدون مسیر است.
  پیوست‌ها به‌صورت شماره‌ای زیر پوشهٔ UUID روی سرور ذخیره می‌شوند، نه با نام کاربر.
  رکورد و hash پیوست تحویل‌شده حتی بعد از DELETE محفوظ می‌مانند؛ برای حفظ صحت
  FETCH همزمان، نسخهٔ فایل‌ها نیز در volume نگه‌داری می‌شوند اما از صندوق قابل دسترسی نیستند.
  هر DATA_DIR فقط متعلق به یک process سرور است؛ startup staging و orphan قبلی را پاک می‌کند.
- HELLO معرفی دامنه است، TLS یا احراز هویت رمزنگاری‌شدهٔ سرورها نیست؛ شبکهٔ آزمایشگاهی
  فقط به loopback میزبان publish شده است و برای اینترنت عمومی طراحی نشده.

## ۷. تطبیق و تحویل

پس از اجرای قسمت ۵، COMPLIANCE.md و گزارش PDF را دوباره بررسی کنید.
فایل‌های پایگاه داده، دانلودها و temp نباید وارد ریپو شوند؛ .gitignore آماده است.
حساب‌های تست و پیوست خارجی با اجرا ایجاد می‌شوند و در ZIP نیستند.
سرور مرجع را از تصویر رسمی load کنید، نه کد جایگزین.

طبق PDF، برای تحویل رسمی هر ۳ نفر باید در repo خصوصی واقعی تاریخچه مشارکت داشته باشند:
حداقل ۱۲ commit معنادار و دست‌کم ۲ commit از هر عضو. تاریخچهٔ ساختگی تولید نشده است.
سرتیم لینک ریپو را در کورسز ثبت می‌کند و هر سه عضو باید کد و آزمایش را بتوانند توضیح دهند.

توقف معمولی (حفظ داده‌ها):

```bash
docker compose down
```

تنها اگر عمداً می‌خواهید کل داده‌های آزمایش را پاک کنید:
`docker compose down -v`.
