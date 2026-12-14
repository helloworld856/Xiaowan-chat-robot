import unittest

import _imports
from app.tools.registry import CHAT_TOOLS


class CalculatorTests(unittest.TestCase):
    def setUp(self):
        tools = {tool.name: tool for tool in CHAT_TOOLS}
        self.assertIn('calculate', tools)
        self.tool = tools['calculate']

    def test_exact_arithmetic_precedence_and_fractional_intermediates(self):
        for expression, expected in (
            ('0.1 + 0.2', '0.3'), ('(1/3 + 1/7) * 21', '10'),
            ('123456789012345678901234567890.01 - 1e-2', '123456789012345678901234567890'),
            ('-2^2 + (-2)**2', '0'), ('2 ^ 3 ^ 2', '512'), ('2^-3', '0.125'),
            ('4^0.5', '2'),
            ('（2.5 + .5）× 4 ÷ 2', '6'), ('abs(-3) + sqrt(25/4)', '5.5'),
            ('10 % 3 + floor(3.9) + ceil(-1.5)', '3'),
        ):
            with self.subTest(expression=expression):
                self.assertEqual(self.tool.invoke({'expression': expression}), expected)

    def test_nonterminating_results_preserve_the_fraction_and_mark_estimates(self):
        self.assertRegex(self.tool.invoke({'expression': '1/3'}), r'^1/3（约 0\.33333')
        self.assertRegex(self.tool.invoke({'expression': 'sqrt(2)'}), r'^约 1\.41421356')
        self.assertRegex(self.tool.invoke({'expression': 'log10(100) + ln(e)'}), r'^约 3')
        self.assertRegex(self.tool.invoke({'expression': 'pi * 2'}), r'^约 6\.283185')

    def test_unit_conversion_uses_exact_factors_and_temperature_offsets(self):
        for expression, source, target, expected in (
            ('1+2.5', '公里', 'm', '3500 m'), ('1', 'in', '厘米', '2.54 厘米'),
            ('0.1', 'kg', 'g', '100 g'), ('2', '斤', '千克', '1 千克'),
            ('212', '°F', '℃', '100 ℃'), ('-40', '摄氏度', '华氏度', '-40 华氏度'),
            ('273.15', 'K', '°C', '0 °C'), ('1/3', '小时', '秒', '1200 秒'),
            ('0.25', 'L', 'mL', '250 mL'), ('1', 'm²', 'cm2', '10000 cm2'),
            ('72', 'km/h', 'm/s', '20 m/s'), ('1', 'GiB', 'MiB', '1024 MiB'),
        ):
            with self.subTest(source=source, target=target):
                result = self.tool.invoke({'expression': expression, 'from_unit': source, 'to_unit': target})
                self.assertEqual(result, expected)

    def test_rejects_invalid_units_and_domains(self):
        for payload, reason in (
            ({'expression': '1', 'from_unit': 'm'}, '同时'),
            ({'expression': '1', 'from_unit': 'm', 'to_unit': 'g'}, '不同'),
            ({'expression': '1', 'from_unit': 'abc', 'to_unit': 'm'}, '不支持'),
            ({'expression': '1/0'}, '零'), ({'expression': 'sqrt(-1)'}, '负数'),
            ({'expression': '0^-2'}, '零'), ({'expression': 'ln(0)'}, '正数'),
        ):
            with self.subTest(payload=payload):
                self.assertIn(reason, self.tool.invoke(payload))

    def test_rejects_code_malformed_expressions_and_unbounded_work(self):
        for expression in (
            '__import__("os")', '().__class__', '[1][0]', 'sqrt(9, 4)', '0x10', 'True', '1;2', '1 2',
            '1+', '(1', '', '1e999999999', '9^9^9', '(10^500)^500', '1+' * 100 + '1',
            '(1e-200)^999.5', '(1e200)^999.5', '²', '1²',
            '(' * 40 + '1' + ')' * 40, '9' * 100, ' ' * 600 + '1',
        ):
            with self.subTest(expression=expression):
                self.assertTrue(self.tool.invoke({'expression': expression}).startswith('计算失败'))
