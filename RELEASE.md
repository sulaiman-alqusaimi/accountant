# نشر إصدار للمحاسب

شغّل الأوامر من جذر المشروع على ويندوز، باستخدام بيئة بايثون التي تحتوي على مكتبات التطبيق وInvoke وPyInstaller. يتطلب التجميع Inno Setup 6، ويتطلب النشر صلاحية الدفع إلى المستودع وإنشاء إصدارات على GitHub.

احفظ تغييرات الشيفرة في Git على فرع `master` قبل النشر. يستخدم البرنامج تسجيل دخول Git Credential Manager، ويمكن استخدام `GH_TOKEN` أو `GITHUB_TOKEN` لواجهة GitHub البرمجية. يستخدم الدفع إعدادات Git المعتادة.

لإصدار جديد، استبدل رقم المثال بالرقم المطلوب وشغّل

```powershell
invoke release --number 2.2
```

يحدّث الأمر رقم الإصدار في `accountant/application.py` ويولّد ملف التحديث `accountant_version_info.json`، ثم يشغّل الاختبارات ويبني المثبّت ويدفع التغييرات إلى GitHub. يرفع المثبّت إلى مسودة ويتحقق من حجمه وبصمته قبل نشر الإصدار بصفة Latest. إذا حدّثت رقم الإصدار في `application.py` مسبقًا، يكفي تشغيل `invoke release`.

للاختبار المحلي دون نشر، استخدم `invoke test` للاختبارات و`invoke installer` لبناء المثبّت داخل `Output` و`invoke update-info` لتوليد ملف التحديث.

يبقى `accountant_version_info.json` محليًا ويتجاهله Git. بعد نجاح النشر على GitHub، يعرض الأمر مساره. ارفع هذا الملف يدويًا إلى خادم التحديثات ثم تحقّق من رقم الإصدار ورابط التنزيل في [ملف التحديث العام](https://sulaiman-alqusaimi.com/media/versions/accountant_version_info.json).
