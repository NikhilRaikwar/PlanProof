import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'

const patterns = [
  // A real Atlas URI has a host or user after the scheme. A docs mention of
  // `mongodb+srv://` with nothing after it is not a credential.
  /mongodb\+srv:\/\/[a-z0-9][^\s"'`]{7,}/i,
  /-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----/,
  /(?:OPENROUTER_API_KEY|AIMLAPI_API_KEY|GEMINI_API_KEY|GROQ_API_KEY|SESSION_SECRET|MONGODB_URI|REDIS_URL)\s*=\s*(?!["']?(?:$|\$\{|<|YOUR_|CHANGEME|local-dev-|mongodb:\/\/(?:127\.0\.0\.1|localhost|mongo)(?::|\/|$)))["']?[^\s"']{12,}/,
]
const files = execFileSync('git', ['ls-files', '-z'], { encoding: 'utf8' })
  .split('\0')
  .filter(Boolean)
  // Product requirement/plan documents can contain deliberately fake connection-string syntax.
  .filter(file => !['.env.example', 'PLANPROOF_PRD.md', 'PLANPROOF_ENGINEERING_BUILD_PLAN.md'].includes(file))

const findings = []
for (const file of files) {
  let text
  try {
    text = readFileSync(file, 'utf8')
  } catch {
    continue
  }
  for (const pattern of patterns) {
    if (pattern.test(text)) findings.push(file)
  }
}

if (findings.length) {
  throw new Error(`Potential credential material detected in: ${[...new Set(findings)].join(', ')}`)
}

console.log('Secret scan passed: no tracked credential patterns detected.')
