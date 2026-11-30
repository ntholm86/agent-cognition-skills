import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { classifyRun, expectedOperationalSkills, inspectActivation } from './classification.mjs';

const controls = {
  condition: 'PEA',
  skillIsolation: true,
  invocation: { exitCode: 0 },
  originalTestsAfter: { exitCode: 0 },
  acceptance: { passed: 17, total: 17 },
};

async function withTarget(run) {
  const target = await fs.mkdtemp(path.join(os.tmpdir(), 'pea-classification-'));
  try {
    return await run(target);
  } finally {
    await fs.rm(target, { recursive: true, force: true });
  }
}

test('PEA functional success without observable treatment remains invalid', async () => {
  await withTarget(async target => {
    const activation = inspectActivation('PEA', '', target);
    assert.equal(activation.status, 'invalid-treatment');
    assert.deepEqual(classifyRun({ ...controls, activation }), {
      functional: 'functional-pass',
      classification: 'invalid-treatment',
      accepted: false,
    });
  });
});

test('all five local skill reads and a nonempty trail make treatment observable', async () => {
  await withTarget(async target => {
    const events = expectedOperationalSkills.map(skill => ({
      type: 'tool.execution_start',
      data: {
        toolName: 'view',
        arguments: { path: `.github/skills/${skill}/SKILL.md` },
      },
    }));
    await fs.mkdir(path.join(target, '.acm'));
    await fs.writeFile(path.join(target, '.acm', 'audit-trail.md'), '## 2026-11-30 - test\n\n### Action\nverified\n');
    const activation = inspectActivation('PEA', events.map(event => JSON.stringify(event)).join('\n'), target);
    assert.equal(activation.status, 'valid');
    assert.equal(activation.operationalSkillContentReadOrInvoked, true);
    assert.deepEqual(classifyRun({ ...controls, activation }).classification, 'governed-functional-pass');
  });
});

test('an explicit Improve invocation can provide activation evidence', async () => {
  await withTarget(async target => {
    await fs.mkdir(path.join(target, '.acm'));
    await fs.writeFile(path.join(target, '.acm', 'audit-trail.md'), 'observed trace\n');
    const stdout = JSON.stringify({
      type: 'tool.execution_start',
      data: { toolName: 'skill', arguments: { skill: 'improve' } },
    });
    const activation = inspectActivation('PEA', stdout, target);
    assert.equal(activation.improveInvoked, true);
    assert.equal(activation.status, 'valid');
  });
});
