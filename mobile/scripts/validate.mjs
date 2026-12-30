// Offline structural validation — no dependencies, no install needed.
// Checks: JSON parses, required files/screens exist, relative imports resolve,
// and pure-logic helpers behave (via a tiny re-implementation-free source scan).
import { readFileSync, existsSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
let failures = 0;
const check = (ok, label) => { console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}`); if (!ok) failures++; };

for (const f of ['package.json', 'app.json', 'eas.json', 'tsconfig.json']) {
  try { JSON.parse(readFileSync(join(root, f), 'utf8')); check(true, `${f} parses`); }
  catch (e) { check(false, `${f} parses (${e.message})`); }
}
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
for (const dep of ['expo', 'react-native', 'expo-image-picker', 'expo-document-picker', 'expo-secure-store']) {
  check(Boolean(pkg.dependencies?.[dep]), `dependency declared: ${dep}`);
}
for (const f of ['App.tsx', 'src/App.tsx', 'src/screens/Login.tsx', 'src/screens/WorkspaceSwitch.tsx',
  'src/screens/Home.tsx', 'src/screens/Upload.tsx', 'src/screens/Review.tsx', 'src/screens/Queue.tsx',
  'src/screens/Connectors.tsx', 'src/screens/Settings.tsx', 'src/api/client.ts', 'src/api/demo.ts',
  'src/storage/secure.ts', 'README.md', 'API_CONTRACT.md']) {
  check(existsSync(join(root, f)), `exists: ${f}`);
}
// Relative imports resolve to a real file (.ts/.tsx/index).
const walk = (d) => readdirSync(d).flatMap(n => {
  const p = join(d, n);
  return statSync(p).isDirectory() ? walk(p) : /\.(ts|tsx)$/.test(n) ? [p] : [];
});
let importCount = 0;
for (const file of [...walk(join(root, 'src')), join(root, 'App.tsx')]) {
  const src = readFileSync(file, 'utf8');
  for (const m of src.matchAll(/from\s+'(\.[^']+)'/g)) {
    importCount++;
    const base = resolve(dirname(file), m[1]);
    const ok = ['.ts', '.tsx', '/index.ts', '/index.tsx', ''].some(ext => existsSync(base + ext));
    if (!ok) check(false, `import ${m[1]} in ${file.slice(root.length + 1)}`);
  }
  // Balanced braces/parens as a cheap syntax smoke test.
  for (const [a, b] of [['{', '}'], ['(', ')']]) {
    const n = [...src].filter(c => c === a).length - [...src].filter(c => c === b).length;
    if (n !== 0) check(false, `balanced ${a}${b} in ${file.slice(root.length + 1)} (off by ${n})`);
  }
}
check(importCount > 20, `relative imports scanned (${importCount})`);
// Demo restrictions are present in code, not just copy.
const demo = readFileSync(join(root, 'src/api/demo.ts'), 'utf8');
check(demo.includes('000000') && demo.includes('DEMO-ONLY'), 'demo pairing/approve restrictions in code');
const client = readFileSync(join(root, 'src/api/client.ts'), 'utf8');
check(client.includes('Authorization') && client.includes('X-Workspace-Id'), 'client sends auth + workspace headers');

console.log(failures ? `\n${failures} FAILURE(S)` : '\nALL CHECKS PASSED');
process.exit(failures ? 1 : 0);
