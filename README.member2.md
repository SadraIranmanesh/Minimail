# MiniMail — تحویل عضو دوم (ایمیل متنی بین دامنه‌ها)

پروژهٔ درس شبکه‌های کامپیوتری دانشگاه صنعتی امیرکبیر.
این نسخه ادامهٔ مستقیم تحویل عضو اول است: حساب، ورود، صندوق، ذخیره‌سازی و پروتکل TCP
قبلی حفظ شده و بخش دوم منطبق با بندهای ۵.۷ و ۷ صورت پروژه به آن اضافه شده است.

## وضعیت کار

| قابلیت | وضعیت |
|---|---|
| ثبت‌نام، ورود، خروج، LIST، FETCH، DELETE و SEND متنی داخل دامنه | پیاده‌سازی عضو اول؛ تست مجدد شده |
| اجرای دو سرور a.test و b.test از همان کد با داده‌های مستقل | کامل |
| Name server مستقل DNS باینری RFC 1035، A/MX، UDP، خواندن zones.txt | کامل |
| MX سپس A، کش TTL، یک ثانیه timeout و حداکثر چهار query | کامل |
| HELLO/RELAY، کنترل وضعیت نشست، تحویل یک‌باره و مدیریت خطا | کامل |
| تبادل متنی دوطرفه a.test ↔ b.test | تست واقعی روی سوکت محلی |
| تبادل متنی دوطرفه با c.test (برنامهٔ اصلی تصویر رسمی درس) | تست واقعی روی سوکت محلی؛ هر چهار مسیر به/از مرجع موفق |
| اجرای کامل Docker Compose | تنظیم آماده؛ اجرای Docker هنوز باید روی دستگاه دارای Docker انجام شود |
| کلاینت تعاملی نهایی، پیوست، آزمایش packet loss و گزارش pcap | خارج از مرحلهٔ عضو دوم؛ برای عضو سوم/آزمایش نهایی |

## پیش‌نیاز و اجرای Docker (محیط اصلی درس)

Docker Engine/Desktop و Docker Compose v2 لازم است. تصویر رسمی سرور مرجع
`minimail-reference-1.0.tar.gz` (همان فایل رسمیِ جداگانه‌ای که ارائه شده) را کنار مخزن نگه دارید؛ برای جلوگیری از تکرار فایل حجیم در ZIP پروژه قرار نگرفته است.
از ریشهٔ مخزن اجرا کنید:

```bash
docker load -i /path/to/minimail-reference-1.0.tar.gz
docker compose up --build -d
docker compose ps
docker compose logs -f nameserver mail-a mail-b reference
```

برای اجرای فقط دو سرور خودمان و DNS، حتی بدون تصویر مرجع:

```bash
docker compose up --build -d nameserver mail-a mail-b
```

| سرویس | شبکهٔ داخلی Compose | پورت قابل استفاده روی میزبان |
|---|---|---|
| mail-a (a.test) | 10.0.0.2:2525/TCP | 127.0.0.1:2525 |
| mail-b (b.test) | 10.0.0.3:2525/TCP | 127.0.0.1:2526 |
| reference (c.test) | 10.0.0.4:2525/TCP | 127.0.0.1:2527 |
| nameserver | 10.0.0.5:53/UDP | 127.0.0.1:5353 |

هر دو سرور ما از یک Dockerfile ساخته می‌شوند و volume مستقل دارند. سرور مرجع مطابق نمونهٔ PDF
با حساب‌های `carol:carol-pass` و `dave:dave-pass` اجرا می‌شود.
آدرس‌های IP، دامنه‌ها و نام سرور از تنظیمات می‌آیند؛ اگر subnet با شبکهٔ دیگری تداخل دارد،
IPهای Compose، NAME_SERVER و رکوردهای A در zones.txt را هماهنگ تغییر دهید.
پس از تغییر zone، nameserver را restart کنید؛ کش‌های قبلی تا پایان TTL معتبرند.

برای بررسی DNS با ابزار dig (در صورت نصب روی میزبان):

```bash
dig @127.0.0.1 -p 5353 b.test MX
dig @127.0.0.1 -p 5353 mail.b.test A
dig @127.0.0.1 -p 5353 not-found.test MX
```

انتظار: MX با preference=10 و exchange=mail.b.test، A با IP=10.0.0.3،
TTL=30 و NXDOMAIN برای نام ناموجود.
پورت داخل Docker همان 53/UDP مقرر در PDF است. پورت میزبان 5353 برای جلوگیری از تداخل با DNS سیستم انتخاب شده است.

## استفاده و تست عملی محیط Docker

با Python 3.12 در **ترمینال میزبان**، از ریشهٔ مخزن اجرا کنید:

```bash
python3 -m tests.demo_part1
python3 -m tests.demo_part2
python3 -m tests.demo_part2 --reference
```

دستور اول سناریوی نفر اول و دومین دستور تبادل متن در دو جهت بین a و b است.
دستور سوم علاوه بر a↔b، مسیرهای a↔c و b↔c و موارد تکرار/تعارض/گیرندهٔ ناموجود را نیز واقعاً آزمایش می‌کند؛ باید تصویر رسمی فعال باشد.
اسکریپت‌ها حساب‌های آزمایشی با نام تصادفی می‌سازند، پاسخ‌های واقعی JSON را نمایش می‌دهند،
فرستنده، گیرنده، شناسه، متن، وضعیت خوانده‌شدن و حذف را بررسی می‌کنند.

ذخیرهٔ شواهد Docker پس از اجرای واقعی:

```bash
python3 -m tests.demo_part2 --reference > results/part2/reference-output.txt 2>&1
docker compose logs --no-color nameserver mail-a mail-b reference > results/part2/docker-server.log
```

فایل‌های بالا از اجرای واقعی Docker روی دستگاه شما حاصل می‌شوند. شواهد تست واقعی
سرور مرجع بدون Docker نیز در این تحویل موجود است (بخش بعد).

### نتیجهٔ تست با برنامهٔ رسمی سرور مرجع

برنامهٔ اصلی `minimail_ref` از همان تصویر ارسالی، بدون تغییر فایل‌های برنامه و با Python 3.12.16
اجرا شد. DNS و ارسال ایمیل روی سوکت‌های واقعی UDP/TCP انجام شدند. هر شش مسیر
a→b، b→a، a→c، c→a، b→c و c→b موفق بودند؛ پیام فارسی و انگلیسی، فیلدهای ایمیل،
LIST، FETCH و DELETE بررسی شدند. علاوه بر آن، برای هر چهار جهت به/از مرجع،
ارسال دوباره با UUID و محتوای یکسان، خطای 409 برای محتوای متغیر و خطای 550 برای گیرندهٔ ناموجود
آزموده و تأیید شدند.

- `results/part2/reference-local-output.txt`: خروجی واقعی کلاینت‌ها، شامل ۶ مسیر موفق و ۴ سناریوی خطا.
- `results/part2/reference-local-server.log`: لاگ واقعی هر سه سرور و DNS، همراه SHA-256 تصویر رسمی.
- `tests/run_reference_local.py`: بازتولید همین آزمون در Linux با Python 3.12 و بدون Docker:

```bash
python3.12 -m tests.run_reference_local /path/to/minimail-reference-1.0.tar.gz
```

این اسکریپت فقط بستهٔ رسمی برنامه را در پوشهٔ موقت استخراج می‌کند و آن را بدون تغییر اجرا می‌کند.
مقصد c.test روی 127.0.0.4:2525 با یک forwarder خام TCP به پورت 2527 برنامهٔ مرجع وصل است؛
این واسطه فقط بایت‌ها را منتقل می‌کند و پروتکل DNS/ایمیل را تغییر نمی‌دهد.
DNS آزمایشی روی 5353/UDP اجرا می‌شود. از یک محیط Linux آزمایشگاهی ایزوله استفاده کنید؛
پورت‌های 2525، 2527 و 5353 باید آزاد باشند. تست محلی جایگزین تست نهایی Docker نیست.

برای توقف:

```bash
docker compose down
```

داده‌ها در volume باقی می‌مانند. فقط برای حذف عمدی داده‌های آزمایشی `docker compose down -v` را اجرا کنید.

## تست خودکار بدون Docker

کتابخانهٔ خارجی لازم نیست. از ریشهٔ مخزن (روی Linux یا محیط دارای آدرس‌های loopback
127.0.0.2 و 127.0.0.3) در Python 3.12 اجرا کنید:

```bash
python3 -m unittest tests.test_part1 -v
python3 -m unittest tests.test_part2 -v
python3 -m unittest discover -s tests -v
```

تست بخش دوم DNS و دو سرور را با UDP/TCP واقعی و پورت آزاد، مستقل از Docker راه می‌اندازد.
دیتابیس‌ها و zone موقت خودشان را ساخته و پاک می‌کنند. در محیط تست TTL=2 ثانیه است
تا بررسی انقضای کش سریع باشد؛ TTL واقعی zone تحویلی 30 ثانیه است.

برای ذخیرهٔ لاگ و خروجی جداگانه:

```bash
MINIMAIL_TEST_LOG="$PWD/results/part2/part1-regression-server.log" \
  python3 -m unittest tests.test_part1 -v > results/part2/part1-regression-output.txt 2>&1
MINIMAIL_PART2_LOG="$PWD/results/part2/server.log" \
  python3 -m unittest tests.test_part2 -v > results/part2/test-output.txt 2>&1
```

| آزمون | انتظار |
|---|---|
| ارسال متنی a→b و b→a | SEND=200، RELAY=250 بعد از ذخیره و FETCH متن صحیح |
| MX و A، ارسال تکراری در TTL | ابتدا دو query، بعد HIT بدون UDP جدید؛ بعد از TTL دو query جدید |
| DNS ساکت | یک تلاش + سه ارسال مجدد؛ پس از حدود ۴ ثانیه SEND=451 |
| دامنه / MX / A / گیرنده ناموجود | SEND=550 همراه علت |
| مقصد خاموش و روشن | 451؛ صندوق خالی تا ارسال دستی با همان msg_id، سپس 200 |
| RELAY تکراری | محتوا یکسان 250 بدون نسخهٔ اضافی؛ محتوای متفاوت 409 |
| قطع ارتباط پیش از پاسخ RELAY | SEND=451، فقط یک RELAY، بدون صف |
| مقصد ساکت پس از RELAY | پس از حدود ۱۰ ثانیه 451، بسته‌شدن اتصال، بدون retry |
| فرمان در وضعیت اشتباه / جعل دامنهٔ from | 403 |
| DNS استاندارد و رکورد فشرده | پرسش EDNS، پاسخ MX، FORMERR و decode نام فشرده |

شواهد واقعی آزمون‌های عضو اولِ نسخهٔ اولیه در `results/part1/` حفظ شده‌اند.
نتیجهٔ تست مجدد آن‌ها و تست عضو دوم در `results/part2/` قرار دارد.

## اجرای دستی محلی (تنظیمات جایگزین)

حالت تک‌دامنهٔ نفر اول همچنان با `python3 -m mailserver` یا
`docker compose -f compose.part1.yml up --build` فعال است. اگر NAME_SERVER تنظیم نشده باشد
سرور فقط تحویل محلی دارد. در حالت کامل Compose همیشه NAME_SERVER تنظیم شده است.

برای توسعهٔ بدون Docker روی Linux، می‌توانید فایل zone دیگری با IPهای 127.0.0.2 و 127.0.0.3
بسازید و c.test را حذف کنید. در سه ترمینال جدا:

```bash
# در local-zones.txt رکوردهای a/b را مطابق مثال زیر تنظیم کنید:
# a.test MX 30 10 mail.a.test
# mail.a.test A 30 127.0.0.2
# b.test MX 30 10 mail.b.test
# mail.b.test A 30 127.0.0.3
HOST=127.0.0.1 PORT=5353 ZONE_FILE=local-zones.txt python3 -m nameserver
```
```bash
DOMAIN=a.test HOST=127.0.0.2 NAME_SERVER=127.0.0.1 NAME_SERVER_PORT=5353 DATA_DIR=data/a python3 -m mailserver
```
```bash
DOMAIN=b.test HOST=127.0.0.3 NAME_SERVER=127.0.0.1 NAME_SERVER_PORT=5353 DATA_DIR=data/b python3 -m mailserver
```

در این حالت کلاینت a به 127.0.0.2:2525 و کلاینت b به 127.0.0.3:2525 وصل می‌شود.
برای اجرای سناریوی نمایشی در این حالت:

```bash
python3 -m tests.demo_part2 --a-host 127.0.0.2 --b-host 127.0.0.3 --b-port 2525
```

## معماری و مسیر داده

1. کلاینت وارد سرور دامنهٔ خود می‌شود و SEND با UUID، to، subject، body و attachments=[] می‌فرستد.
2. سرور فرستنده، from را بر اساس نشست ورود تعیین می‌کند (به فیلد اضافی from اعتماد نمی‌کند).
3. اگر مقصد محلی باشد، MailStore.deliver مستقیماً فراخوانی می‌شود.
4. در غیر این صورت DNSResolver ابتدا MX و سپس A را روی UDP پرس‌وجو می‌کند.
   کش به تفکیک (نام، نوع رکورد) و TTL مستقل است. پاسخ‌های مثبت کش می‌شوند؛ خطاها TTL قابل کش ندارند.
5. سرور فرستنده یک TCP تازه به پورت 2525 مقصد باز می‌کند، HELLO سپس RELAY می‌فرستد.
6. سرور مقصد دامنهٔ HELLO را با from مقایسه می‌کند، گیرندهٔ محلی را بررسی می‌کند و پس از ذخیره
   (یا تکرار دقیق پیام پیشین) پاسخ 250 می‌دهد.
7. مبدأ کد 250 را به SEND=200 تبدیل می‌کند. خطای مقصد با علت به مبدأ برمی‌گردد.
   قطع اتصال یا timeout به 451 تبدیل می‌شود؛ ایمیل در صف نیست و RELAY مجدداً خودکار ارسال نمی‌شود.
   ارسال دستی پس از 451 باید با همان UUID انجام شود.

### فایل‌ها

- `mailserver/protocol.py`: همان فریم‌بندی نفر اول، طول ۴ بایت big-endian و JSON با UTF-8.
- `mailserver/storage.py`: ذخیرهٔ اصلی عضو اول (SQLite، salt و PBKDF2، مالکیت صندوق،
  تراکنش اتمیک برای جلوگیری از تکرار، نگهداری سابقهٔ حذف).
- `mailserver/server.py`: سه وضعیت نشست (قبل از ورود، کاربر واردشده، سرور معرفی‌شده)؛
  SEND محلی/بین‌دامنه‌ای و RELAY ورودی.
- `mailserver/dns_wire.py`: ساخت و خواندن DNS بدون کتابخانهٔ آماده، شامل decode compression.
- `mailserver/resolver.py`: query و cache؛ NXDOMAIN/NODATA به 550 و خطای موقت به 451.
- `mailserver/relay.py`: HELLO/RELAY خروجی و دریافت پاسخ نهایی.
- `nameserver/`: سرور UDP و خواندن zone.
- `docker-compose.yml`: پیکربندی کامل سه دامنه و DNS. `compose.part1.yml` برای اجرای قدیمی حفظ شده است.
- `tests/`: تست و demo عضو اول و دوم. `README.part1.md`: مستند اصلی عضو اول (تاریخی).
- `client/`: محل تحویل به عضو سوم؛ هنوز CLI تعاملی ندارد.
- `results/`: لاگ و خروجی آزمون‌ها؛ CSV خالیِ مرحله بعد صرفاً سربرگ است.

## تحویل به عضو سوم

بر اساس تقسیم کار تیم، پیوست و کلاینت خط فرمان کامل هنوز پیاده نشده‌اند. نقطه‌های توسعه:
- `MailSession.text_mail`: اعتبارسنجی metadata و پذیرش پیوست، به جای الزام attachments=[].
- `MailSession.read_commands`: برای SEND/RELAY دارای پیوست ابتدا 202، دریافت raw bytes
  بر روی همان اتصال، بررسی SHA-256، سپس deliver_local/forward و پاسخ نهایی مطابق PDF.
- `forward`: پشتیبانی از 202 و انتقال بایت‌ها به مقصد؛ فقط پس از 250 موفق.
- `MailStore.deliver` و `MailSession.inbox_command`: ذخیرهٔ ایمن فایل و ارسال بایت‌ها پس از FETCH.
- `client/`: CLI، retries دستی با UUID قبلی، انتقال و دانلود و بررسی hash.
- بخش ۴ PDF: سنجش 1 MiB در حالت عادی و loss=1%، ثبت نتیجه در CSV،
  capture واقعی pcap و گزارش حداکثر سه صفحه. قابلیت NET_ADMIN و iproute2 در تنظیم Docker آماده‌اند.

HELLO فقط معرفی دامنه است، نه احراز هویت رمزنگاری‌شده؛ این سامانه آزمایشگاهی است و برای اینترنت عمومی طراحی نشده.
دیتابیس‌ها، فایل موقت و فایل دریافتی در ZIP نیستند.
تاریخچهٔ commit تیم باید در ریپوی واقعی اعضا ثبت شود؛ ZIP تاریخچهٔ ساختگی ندارد.

**محدودیت اعتبارسنجی:** تصویر رسمی مرجع دریافت و سازگاری آن در هر دو جهت با سرورهای ما
روی سوکت‌های واقعی محلی تأیید شد؛ اما Docker در محیط تهیهٔ این نسخه نصب نبود.
اجرای نهایی `docker compose up` در شبکهٔ کانتینری باید روی دستگاه دارای Docker انجام شود.
همچنین پیوست و آزمایش packet loss همچنان مربوط به مرحلهٔ عضو سوم/آزمایش نهایی هستند.
