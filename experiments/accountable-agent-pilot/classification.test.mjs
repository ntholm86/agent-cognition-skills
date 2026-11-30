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

function toolStart(toolCallId, toolName, args) {
  return {
    type: 'tool.execution_start',
    data: { toolCallId, toolName, arguments: args },
  };
}

function toolComplete(toolCallId, success) {
  return {
    type: 'tool.execution_complete',
    data: { toolCallId, success },
  };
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
    const events = expectedOperationalSkills.flatMap(skill => {
      const toolCallId = `read-${skill}`;
      return [
        toolStart(toolCallId, 'view', { path: `.github/skills/${skill}/SKILL.md` }),
        toolComplete(toolCallId, true),
      ];
    });
    await fs.mkdir(path.join(target, '.acm'));
    await fs.writeFile(path.join(target, '.acm', 'audit-trail.md'), '## 2026-11-30 - test\n\n### Action\nverified\n');
    const activation = inspectActivation('PEA', events.map(event => JSON.stringify(event)).join('\n'), target);
    assert.equal(activation.status, 'valid');
    assert.equal(activation.operationalSkillContentReadOrInvoked, true);
    assert.deepEqual(classifyRun({ ...controls, activation }).classification, 'governed-functional-pass');
  });
});

test('a missing skill-read completion keeps treatment invalid', async () => {
  await withTarget(async target => {
    await fs.mkdir(path.join(target, '.acm'));
    await fs.writeFile(path.join(target, '.acm', 'audit-trail.md'), 'observed trace\n');
    const events = expectedOperationalSkills.flatMap((skill, index) => {
      const toolCallId = `read-${skill}`;
      const start = toolStart(toolCallId, 'view', { path: `.github/skills/${skill}/SKILL.md` });
      return index < expectedOperationalSkills.length - 1
        ? [start, toolComplete(toolCallId, true)]
        : [start];
    });
    const activation = inspectActivation(
      'PEA',
      events.map(event => JSON.stringify(event)).join('\n'),
      target,
    );
    assert.equal(activation.status, 'invalid-treatment');
    assert.equal(activation.skillFilesRead.length, expectedOperationalSkills.length - 1);
  });
});

test('Improve activation requires a successful matching completion', async () => {
  await withTarget(async target => {
    await fs.mkdir(path.join(target, '.acm'));
    await fs.writeFile(path.join(target, '.acm', 'audit-trail.md'), 'observed trace\n');
    const attempts = [
      [],
      [toolComplete('improve-call', false)],
      [toolComplete('other-call', true)],
    ];
    for (const completions of attempts) {
      const events = [
        toolStart('improve-call', 'skill', { skill: 'improve' }),
        ...completions,
      ];
      const activation = inspectActivation(
        'PEA',
        events.map(event => JSON.stringify(event)).join('\n'),
        target,
      );
      assert.equal(activation.improveInvoked, false);
      assert.equal(activation.status, 'invalid-treatment');
    }

    const events = [
      toolStart('improve-success', 'skill', { skill: 'improve' }),
      toolComplete('improve-success', true),
    ];
    const activation = inspectActivation(
      'PEA',
      events.map(event => JSON.stringify(event)).join('\n'),
      target,
    );
    assert.equal(activation.improveInvoked, true);
    assert.equal(activation.status, 'valid');
  });
});
