import copy
import random
import unittest

from common import EXAMPLE_SPEC
from meta_ads.validation import validate_spec


def mutate(**changes):
    s = copy.deepcopy(EXAMPLE_SPEC)
    for path, value in changes.items():
        obj = s
        keys = path.split("__")
        for k in keys[:-1]:
            obj = obj[int(k)] if k.isdigit() else obj[k]
        last = keys[-1]
        obj[int(last) if last.isdigit() else last] = value
    return s


class ValidationTests(unittest.TestCase):
    def assertError(self, spec, needle, account=None):
        errs = validate_spec(spec, account).errors
        self.assertTrue(any(needle in e for e in errs), f"'{needle}' no está en {errs}")

    def test_example_spec_passes(self):
        rep = validate_spec(EXAMPLE_SPEC)
        self.assertEqual(rep.errors, [])
        self.assertTrue(rep.as_dict()["all_paused"])

    def test_paused_enforced_everywhere(self):
        for path in ("campaign__status", "adsets__0__status", "ads__3__status"):
            rep = validate_spec(mutate(**{path: "ACTIVE"}))
            self.assertEqual(rep.verdict, "BLOQUEADO", path)
            self.assertFalse(rep.as_dict()["all_paused"])

    def test_budget_limits(self):
        self.assertError(mutate(adsets__0__daily_budget=500), "aprobado")
        self.assertError(EXAMPLE_SPEC, "tope de cuenta", {"budget": {"max_daily_account": 50}})
        self.assertError(EXAMPLE_SPEC, "tope por ad set", {"budget": {"max_daily_per_adset": 10}})
        self.assertError(mutate(meta__approved_budget_daily=0), "approved_budget_daily")
        self.assertError(mutate(adsets__0__daily_budget="40"), "número > 0")
        self.assertError(mutate(adsets__0__daily_budget=-5), "número > 0")

    def test_cbo_conflicts(self):
        s = mutate(campaign__daily_budget=100)
        self.assertError(s, "usa CBO")
        s = copy.deepcopy(EXAMPLE_SPEC)
        del s["adsets"][0]["daily_budget"]
        self.assertError(s, "sin presupuesto")
        self.assertError(mutate(campaign__lifetime_budget=500), "end_time")

    def test_account_mismatch(self):
        self.assertError(EXAMPLE_SPEC, "≠ cuenta configurada", {"ad_account_id": "act_999"})
        self.assertError(EXAMPLE_SPEC, "Moneda", {"currency": "USD"})

    def test_strategy_coherence(self):
        self.assertError(mutate(adsets__0__optimization_goal="THRUPLAY"), "incompatible")
        self.assertError(mutate(adsets__0__promoted_object={}), "promoted_object")
        self.assertError(mutate(campaign__objective="CONVERSIONS"), "no válido")

    def test_references_and_duplicates(self):
        self.assertError(mutate(ads__0__creative_key="nope"), "creative_key inexistente")
        self.assertError(mutate(ads__0__adset_key="nope"), "adset_key inexistente")
        self.assertError(mutate(adsets__1__key="as_dolor"), "duplicado")
        self.assertError(mutate(ads__1__name="AD_DOLOR_H1"), "duplicado")

    def test_creative_checks(self):
        self.assertError(mutate(creatives__0__link="http://inseguro.com"), "https")
        self.assertError(mutate(creatives__0__cta="BUY_IT"), "CTA")
        self.assertError(mutate(creatives__0__primary_text="PENDIENTE"), "pendiente")
        self.assertError(mutate(creatives__0__headline=""), "obligatorios")
        w = validate_spec(mutate(creatives__0__headline="x" * 50)).warnings
        self.assertTrue(any("headline > 40" in x for x in w))

    def test_targeting_and_dates(self):
        self.assertError(mutate(adsets__0__targeting__age_min=70), "rango de edad")
        self.assertError(mutate(adsets__0__end_time="2020-01-01T00:00:00"), "pasado")
        self.assertError(mutate(adsets__0__start_time="mañana"), "ISO-8601")
        s = mutate(campaign__special_ad_categories=["HOUSING"])
        s["adsets"][0]["targeting"]["genders"] = [1]
        self.assertError(s, "categoría especial")

    def test_policy_flags(self):
        s = mutate(creatives__0__primary_text="¿Sufres de dolor de espalda? Resultados garantizados. Pierde 10 kg.")
        rep = validate_spec(s)
        self.assertTrue(any("POLÍTICA (bloqueante)" in e for e in rep.errors))   # atributo personal → bloquea
        self.assertGreaterEqual(len(rep.policy), 2)                                 # garantía y peso → avisos

    def test_adversarial_policy_battery(self):
        from meta_ads.policy import scan
        must_flag = ["Sabemos que estás endeudado", "Para ti que sufres ansiedad", "Tienes diabetes?",
                     "Te sobran unos kilos", "Cures diabetes", "Revierte la diabetes tipo 2",
                     "Bitcoin, rentabilidad del 20% mensual", "risk-free investment", "Guaranteed results",
                     "Are you gay?", "Lose weight fast", "Perca 10 kg", "Você tem dívidas?", "Ganhe R$ 5.000",
                     "ＧＡＲＡＮＴＩＺＡＤＯＳ resultados", "Resultados g4rantizados", "Pi\u00aderde 10 kilos", "Pierde diez kilos",
                     "▶️ reproducir", "Tienes 3 mensajes nuevos 🔔", "Cómo perder 8 kilos en 8 semanas",
                     "Atención, mujeres de más de 40:", "Alumnos con 5.000€/mes", "Gana 3.000 € al mes"]
        for t in must_flag:
            self.assertTrue(scan(t), f"no detectado: {t!r}")
        must_pass = ["Desde 9,99 €/mes", "Envío gratis, 4,95 € al mes", "Cura de jamón ibérico", "El Gordo de Navidad",
                     "Precio garantizado", "Envío garantizado en 24 h", "¿Estás listo para el Black Friday?",
                     "¿Eres de Madrid?", "Hacerlo todo tú sin complicarte", "Llenar tu agenda con 30 pacientes nuevos"]
        for t in must_pass:
            self.assertEqual(scan(t), [], f"falso positivo: {t!r}")

    def test_budget_loopholes_closed(self):
        s = mutate(adsets__0__lifetime_budget=99999, adsets__0__end_time="2027-12-31T00:00:00")
        del s["adsets"][0]["daily_budget"]
        s["adsets"][0]["start_time"] = "2027-12-30T00:00:00"
        self.assertError(s, "aprobado")                                   # lifetime prorrateado cuenta para el tope
        self.assertError(mutate(meta__approved_budget_daily=1e9), "tope de la cuenta", {"budget": {"max_daily_account": 300}})
        self.assertTrue(any("Sin topes de cuenta" in w for w in validate_spec(EXAMPLE_SPEC).warnings))

    def test_special_categories_enforced(self):
        self.assertError(mutate(campaign__special_ad_categories=["FOO"]), "no válidas")
        self.assertError(EXAMPLE_SPEC, "omite", {"special_ad_categories": ["FINANCIAL_PRODUCTS_SERVICES"]})
        credit = mutate(creatives__0__primary_text="Préstamo rápido sin consultar ASNEF")
        self.assertError(credit, "categoría especial")
        s = mutate(campaign__special_ad_categories=["HOUSING"], campaign__special_ad_category_country=["ES"])
        s["adsets"][0]["targeting"]["geo_locations"] = {"zips": [{"key": "ES:28001"}]}
        self.assertError(s, "código postal")
        s["adsets"][0]["targeting"]["geo_locations"] = {"custom_locations": [{"latitude": 40, "longitude": -3, "radius": 1}]}
        self.assertError(s, "radio")
        self.assertError(mutate(ads__0__effective_status="ACTIVE"), "effective_status")

    def test_placeholders_case(self):
        self.assertError(mutate(creatives__0__primary_text="Lorem ipsum dolor"), "pendiente")
        self.assertEqual(validate_spec(mutate(creatives__0__primary_text="Tu tarea pendiente, hecha")).errors, [])

    def test_url_tag_macros_are_not_placeholders(self):
        self.assertEqual(validate_spec(EXAMPLE_SPEC).errors, [])

    def test_fuzz_never_crashes(self):
        rnd = random.Random(1)
        junk = [None, 1, -1, 0.5, "", "x", [], {}, [1, "a"], {"a": 1}, True, "ACTIVE", {"status": "ACTIVE"}]
        keys = ["meta", "account_id", "campaign", "adsets", "creatives", "ads", "kpi", "page_id"]
        for _ in range(1500):
            s = copy.deepcopy(EXAMPLE_SPEC)
            for _ in range(rnd.randint(1, 4)):
                if rnd.random() < 0.5:
                    s[rnd.choice(keys)] = rnd.choice(junk)
                else:
                    coll = rnd.choice(["adsets", "creatives", "ads"])
                    if isinstance(s.get(coll), list) and s[coll]:
                        item = rnd.choice(s[coll])
                        if isinstance(item, dict) and item:
                            item[rnd.choice(list(item))] = rnd.choice(junk)
            validate_spec(s, rnd.choice([None, {}, {"budget": "x"}, {"kpi": 3}]))
        validate_spec([])  # type: ignore[arg-type]
        validate_spec("x")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
