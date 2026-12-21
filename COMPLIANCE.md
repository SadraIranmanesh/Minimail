# ماتریس بررسی خواسته‌های صورت پروژه MiniMail

مرجع: PDF درس، بخش‌های ۵ تا ۱۱. وضعیت «آزموده» یعنی اجرای واقعی روی TCP/UDP محلی
در Python 3.12.16؛ «آماده اجرا در Docker» یعنی کد و تنظیمات موجود اما محیط تهیه فایل،
Docker و CAP_NET_ADMIN/CAP_NET_RAW نداشته است.

| بند PDF | خواسته | پیاده‌سازی و شاهد | وضعیت |
|---|---|---|---|
| ۵.۱، ۵.۲ | فریم طول ۴ بایت، JSON UTF-8، سقف 1 MiB، دریافت تکه‌ای، کنترل خطا | protocol.py، test_part1 | آزموده |
| ۵.۳، ۶.۱ | REGISTER/LOGIN/QUIT، salt و PBKDF2، یکتایی و نشست | server/storage، CLI، ۱۲ تست عضو۱ | آزموده |
| ۵.۴–۵.۶ | SEND/LIST/FETCH/DELETE، UUID، مالکیت صندوق و read، ماندگاری حذف | server/storage، test_part1، test_part3 | آزموده |
| ۶.۱ | حداقل پنج کلاینت و عدم توقف در خرابی یک اتصال | ThreadingTCPServer، test_part1 | آزموده |
| ۵.۷، ۷.۱ | DNS UDP 53 استاندارد RFC 1035، MX سپس A، TTL، چهار query | dns_wire/resolver/nameserver، test_part2 | آزموده؛ پورت 53 داخل Docker |
| ۷.۲ | zones.txt رکورد و TTL هر سه دامنه | zone و docker-compose | فایل موجود؛ اجرای Docker باقی است |
| ۷.۳ | a↔b، مرجع c، مقصد خاموش، 451/550/409، عدم queue/retry | relay.py، test_part2، demo_part2 --reference | آزموده با مرجع واقعی |
| ۵.۸، ۸.۱ | metadata نام/اندازه/hash، 202 و size raw بدون header | attachments.py، client/api.py، server.py، relay.py | آزموده |
| ۸.۱ | temp، بررسی SHA-256، ثبت فقط پس از تکمیل همه فایل‌ها | storage.py، ۱۱ تست part3 | آزموده |
| ۸.۳ | فایل یک MiB، hash برابر، خرابی hash با LIST بعدی همان نشست، partial timeout و قطع اتصال | test_part3، demo_full؛ logs و CSV | آزموده |
| ۸.۳ | شکست دانلود نباید نسخه سالم را حذف کند | test_part3 (retry FETCH)، client/api.py | آزموده |
| ۶.۱ و تقسیم کار | کلاینت خط فرمان کامل | client/__main__.py + Dockerfile، CLI end-to-end test | آزموده |
| ۹.۱ | اجرای سه دامنه و DNS در Docker | compose + Dockerfileها + reference رسمی | آماده اجرا در Docker، تأیید واقعی باقی است |
| ۹.۱ | سازگاری پیوست با مرجع | demo_full، شش مسیر 1 MiB، هش یکسان و هر شش replay/conflict پس از DELETE | آزموده با برنامهٔ رسمی بدون Docker |
| ۹.۲، ۹.۳ | آزمایش 1 MiB عادی و 10ms+1% loss روی egress سرورهای خود، ثبت زمان و نتیجه | run_docker_experiment.py، CSV واقعی local + اجرای دو حالت Docker | آمادگی کامل ابزار؛ اندازه‌گیری Docker باقی است |
| ۹.۳ | قطع مقصد حین انتقال، 451 و پاکسازی | آزمون واقعی socket؛ docker_disconnect.py برای قطع کانتینر | محلی آزموده؛ سناریوی Docker باقی است |
| ۹.۱، ۹.۳ | گزارش حداکثر سه صفحه، PCAP و شماره بسته TCP/DNS/retransmission | network-report.pdf دو صفحه‌ای، run_docker_experiment.py و build_report.py | گزارش شواهد محلی موجود؛ PCAP و شماره واقعی pending |
| ۱۰ | کد سه جزء + Dockerfile، Compose، zone، README | ساختار تحویلی | موجود |
| ۱۰ | خروجی تست‌ها، logs، results.csv، اندازه/hash/زمان، عدم DB و download در repo | results/ و .gitignore | موجود؛ داده Docker هنوز باید ثبت شود |
| ۱۱ | عدم استفاده از کتابخانهٔ آماده DNS/Mailserver | فقط استاندارد پایتون؛ برای تولید گزارش ReportLab | رعایت شده |
| ۱۱ | ۱۲ commit معنادار و ۲ commit هر عضو، ریپوی خصوصی | در ریپوی مشترک واقعی تیم باید ثبت شود | مسئولیت تیم؛ ZIP تاریخچه ساختگی ندارد |

## بازبینی پیش از ارسال در کورسز

- [ ] Image رسمی را load و چهار سرویس را در Docker اجرا کنید.
- [ ] python -m tests.run_docker_experiment را اجرا کنید تا capture و داده Docker و گزارش کامل تولید شود.
- [ ] فایل‌های pcap را با frame.number درج‌شده در packet-evidence.csv در Wireshark بررسی کنید.
- [ ] زمان و hash دو حالت در results.csv و گزارش را تطبیق دهید و وضعیت pending نباشد.
- [ ] تاریخچه واقعی Git هر عضو و دسترسی تدریسیار به repo خصوصی را بررسی کنید.
- [ ] runtime data/download/temp، فایل تصویر مرجع حجیم و رمز شخصی را commit نکنید.

این ماتریس بین **کد کامل‌شده**، **تست واقعی انجام‌شده** و **شواهدی که هنوز نیاز به اجرای
Docker دارند** تفکیک می‌کند؛ هیچ موفقیت فرضی یا PCAP مصنوعی ادعا نشده است.
