from .calculator import MAX_LENGTH


CALCULATOR_SPEC = {
    'type': 'function',
    'function': {
        'name': 'calculate',
        'description': (
            '精确计算四则运算、幂和数学表达式，或将表达式的值换算为另一单位。'
            '仅在换算时同时填写 from_unit 和 to_unit。保留结果中的近似标记。'
        ),
        'parameters': {
            'type': 'object',
            'properties': {
                'expression': {
                    'type': 'string',
                    'maxLength': MAX_LENGTH,
                    'description': (
                        '不带单位的算式，例如 (0.1+0.2)*2^3、sqrt(9) 或 1/3。'
                        '支持 + - * / %（取余）^ **、括号、abs、sqrt、floor、ceil、ln、log10、pi、e。'
                    ),
                },
                'from_unit': {
                    'type': 'string',
                    'description': (
                        '原单位。支持长度、面积、体积、质量、时间、速度、温度和数据大小，'
                        '如 km、m²、L、kg、h、km/h、°C、GiB。'
                    ),
                },
                'to_unit': {
                    'type': 'string',
                    'description': '目标单位，如 m、cm²、mL、g、min、m/s、°F、MiB。',
                },
            },
            'required': ['expression'],
            'additionalProperties': False,
        },
    },
}
