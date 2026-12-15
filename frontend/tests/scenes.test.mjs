import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileModule} from './vue-harness.mjs';

const {matchEffect} = compileModule(fs.readFileSync(new URL('../src/ts/scenes.ts', import.meta.url), 'utf8'));

test('only complete easter egg commands are local', () => {
    for (const [text, kind] of [['/烟花','fireworks'],['/撒花','petals'],['/流星雨','meteors'],['/比心','heart'],['小晚，放烟花！','fireworks']]) {
        assert.equal(matchEffect(text), kind);
    }
    for (const text of ['烟花', '想看流星雨', '小晚，放烟花的时候能放歌吗？', '/烟花 帮我解释', '前文\n/撒花', '/help']) {
        assert.equal(matchEffect(text), undefined);
    }
});
