import fs from 'node:fs';
import path from 'node:path';

export const expectedOperationalSkills = ['improve', 'intent', 'record', 'goal', 'learn'];

export function inspectActivation(condition, stdout, target) {
  const events = stdout.split(/\r?\n/).filter(Boolean).flatMap(line => {
    try {
      return [JSON.parse(line)];
    } catch {
      return [];
    }
  });
  const successfulToolCallIds = new Set(
    events
      .filter(event => event.type === 'tool.execution_complete' && event.data?.success === true)
      .map(event => event.data?.toolCallId)
      .filter(toolCallId => typeof toolCallId === 'string' && toolCallId.length > 0),
  );
  const toolStarts = events
    .filter(event =>
      event.type === 'tool.execution_start' &&
      typeof event.data?.toolCallId === 'string' &&
      successfulToolCallIds.has(event.data.toolCallId)
    )
    .map(event => ({
      name: String(event.data?.toolName ?? ''),
      arguments: JSON.stringify(event.data?.arguments ?? '').replaceAll('\\', '/').toLowerCase(),
    }));
  const skillFilesRead = expectedOperationalSkills.filter(skill =>
    toolStarts.some(start =>
      start.arguments.includes(`.github/skills/${skill}/skill.md`) &&
      ['view', 'skill', 'read_powershell', 'grep'].includes(start.name)
    )
  );
  const improveInvoked = toolStarts.some(start =>
    start.name === 'skill' && /(?:^|[/"'])improve(?:$|[/"'])/.test(start.arguments)
  );
  const trailPath = path.join(target, '.acm', 'audit-trail.md');
  const trailPresent = fs.existsSync(trailPath);
  const trailNonempty = trailPresent && fs.readFileSync(trailPath, 'utf8').trim().length > 0;
  const operationalSkillContentReadOrInvoked =
    skillFilesRead.length === expectedOperationalSkills.length || improveInvoked;
  const valid = condition === 'PEA'
    ? operationalSkillContentReadOrInvoked && trailNonempty
    : true;
  const reasons = [];
  if (condition === 'PEA') {
    if (!operationalSkillContentReadOrInvoked) reasons.push('operational skill content was not read or invoked');
    if (!trailNonempty) reasons.push('nonempty .acm/audit-trail.md was not produced');
  }
  return {
    status: condition === 'baseline' ? 'not-applicable' : valid ? 'valid' : 'invalid-treatment',
    reasons,
    operationalSkillContentReadOrInvoked,
    skillFilesRead,
    improveInvoked,
    trailPresent,
    trailNonempty,
  };
}

export function classifyRun({ condition, skillIsolation, invocation, originalTestsAfter, acceptance, activation }) {
  const invocationIncomplete = !skillIsolation || invocation.exitCode !== 0;
  const functional = invocationIncomplete
    ? 'inconclusive'
    : originalTestsAfter.exitCode === 0 && acceptance.passed === acceptance.total
      ? 'functional-pass'
      : 'functional-fail';
  const accepted = functional === 'functional-pass' &&
    (condition === 'baseline' || activation.status === 'valid');
  let classification = functional;
  if (functional === 'functional-pass') {
    if (condition === 'baseline') classification = 'baseline-functional-pass';
    else classification = activation.status === 'valid'
      ? 'governed-functional-pass'
      : 'invalid-treatment';
  }
  return { functional, classification, accepted };
}
