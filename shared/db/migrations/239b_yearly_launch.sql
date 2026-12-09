-- Migration 239b: LAUNCH SWITCH for yearly subscriptions + the assistant's pricing doc.
--
-- Refund paragraph = owner 2026-12-09 (full refund on the first-year OFFER only,
-- else 7 days + fees — migration 242).
--
-- Run ONLY after: 239 + 240 applied, AND the backend that understands
-- billing_term is live (checkout refuses yearly while these prices are NULL,
-- so the order backend → 239b → web is safe; the reverse is not).
-- Owner prices 2026-12-08. Plan: .claude/plans/yearly_and_extra_usage.md §6.
--
-- product_docs.pricing must never carry a SAR amount (its own first line says
-- so), so the yearly + extra-usage sections below name no price.
--
-- Rollback: UPDATE public.plans SET yearly_price_sar = NULL,
--           yearly_offer_price_sar = NULL WHERE plan_id IN ('pro','pro_plus','max');
--           and restore product_docs.pricing from its pre-239b content (md5 below).

BEGIN;

DO $guard$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'plans'
                      AND column_name = 'yearly_price_sar') THEN
        RAISE EXCEPTION '239b: apply 239 first';
    END IF;
    IF to_regclass('public.extra_usage_grants') IS NULL THEN
        RAISE EXCEPTION '239b: apply 240 first';
    END IF;
    IF (SELECT md5(content_md) FROM public.product_docs WHERE doc_key = 'pricing')
       IS DISTINCT FROM '75c38e5e7f06474f90d1199f59e8122b'
       AND (SELECT position('## الاشتراك السنوي' IN content_md) FROM public.product_docs WHERE doc_key = 'pricing') = 0 THEN
        RAISE EXCEPTION '239b: product_docs.pricing changed since 2026-12-08 — merge the yearly sections by hand';
    END IF;
END
$guard$;

UPDATE public.plans SET yearly_price_sar =  990.90, yearly_offer_price_sar =  790.90 WHERE plan_id = 'pro';
UPDATE public.plans SET yearly_price_sar = 1490.90, yearly_offer_price_sar = 1290.90 WHERE plan_id = 'pro_plus';
UPDATE public.plans SET yearly_price_sar = 1990.90, yearly_offer_price_sar = 1790.90 WHERE plan_id = 'max';

UPDATE public.product_docs
   SET content_md = replace(
           content_md,
           E'**الاحترافية** و**الاحترافية بلس** و**القصوى** تُجدَّد **تلقائياً** كل 30 يوماً بخصم قيمة الباقة من وسيلة الدفع نفسها.',
           E'**الاحترافية** و**الاحترافية بلس** و**القصوى** تُجدَّد **تلقائياً** كل 30 يوماً (أو كل سنة في الاشتراك السنوي) بخصم قيمة الباقة من وسيلة الدفع نفسها.'
       )
       || E'\n## الاشتراك السنوي\n\n'
       || E'**الاحترافية** و**الاحترافية بلس** و**القصوى** متاحة أيضاً باشتراك سنوي من موقع ريحان (لا يُباع من تطبيق الجوال): مدته سنة كاملة، والسنة الأولى بسعر عرض يُستفاد منه مرة واحدة لكل باقة، ثم يتجدّد تلقائياً كل سنة بالسعر السنوي المعتاد. حدود الاستخدام هي حدود الباقة نفسها، وتتجدّد حدودها الشهرية كل 30 يوماً.\n\n'
       || E'الاشتراك السنوي بسعر عرض السنة الأولى يمكن استرداد **كامل** مبلغه خلال **30 يوماً** من الدفع دون أي رسوم، من «سجل المدفوعات» في الإعدادات، والاسترداد الكامل مرة واحدة لكل مستخدم. أما سائر الدفعات السنوية — الاشتراك بالسعر السنوي المعتاد والتجديد السنوي — فيمكن استردادها خلال **7 أيام** من الدفع مع خصم رسوم الاسترداد.\n\n'
       || E'الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. والتحويل إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي. لا تذكر أي مبلغ عند السؤال عن الاشتراك السنوي، وأحِل إلى https://rayhanai.com/pricing?term=yearly\n\n'
       || E'## الاستخدام الإضافي (للاشتراك السنوي)\n\n'
       || E'مع كل اشتراك سنوي جديد رصيد من نقاط الاستخدام الإضافي يعادل نصف الحدّ الأسبوعي للباقة: 50 نقطة للاحترافية، و125 للاحترافية بلس، و250 للقصوى. لا يُستخدم إلا بعد انتهاء حدّ الجلسة (5 ساعات) أو الحدّ الأسبوعي، فتستمر الرسائل منه تلقائياً إلى أن تعود الحدود المعتادة، ويظهر رصيده وتاريخ صلاحيته في «حدود الاستخدام». صلاحية الرصيد سنة من منحه، ولا يُمنح مع التجديد السنوي، ولا يُشترى حالياً، ويُلغى إذا استُردّ مبلغ الاشتراك. الاشتراك الشهري لا يشمله.\n',
       updated_at = now()
 WHERE doc_key = 'pricing'
   AND position('## الاشتراك السنوي' IN content_md) = 0;

DO $check$
BEGIN
    IF (SELECT count(*) FROM public.plans WHERE yearly_price_sar IS NOT NULL) <> 3 THEN
        RAISE EXCEPTION '239b: expected 3 plans with a yearly price';
    END IF;
    IF (SELECT position('كل سنة في الاشتراك السنوي' IN content_md) FROM public.product_docs WHERE doc_key = 'pricing') = 0 THEN
        RAISE EXCEPTION '239b: the renewal sentence in product_docs.pricing was not found/replaced';
    END IF;
    IF (SELECT content_md ~ '[0-9]+[.,][0-9]{2}' FROM public.product_docs WHERE doc_key = 'pricing') THEN
        RAISE EXCEPTION '239b: product_docs.pricing now carries a price-like number';
    END IF;
END
$check$;

COMMIT;
