/**
 * Scans the built frontend bundle (dist/) for accidentally embedded secrets
 * and verifies that the conservative CSP meta tag was injected into dist/index.html.
 */
import fs from 'node:fs'
import path from 'node:path'

const DIST_DIR = path.resolve(import.meta.dirname, '..', '..', 'dist')

const SECRET_PATTERNS = [
  { name: 'Groq API key', regex: /\bgsk_[A-Za-z0-9_-]{8,}/g },
  { name: 'Slack webhook URL', regex: /https:\/\/hooks\.slack\.com\/services\/[^\s"'`]+/g },
  { name: 'Slack token', regex: /\bxox[baprs]-[A-Za-z0-9-]+/g },
  { name: 'Trello token', regex: /\bATTA[A-Za-z0-9_-]{20,}/g },
  { name: 'Password hash', regex: /\$2[aby]\$\d{2}\$[./A-Za-z0-9]{20,}/g },
  { name: 'Env secret literal', regex: /\b(?:GROQ_API_KEY|TRELLO_TOKEN|SLACK_WEBHOOK_URL|SLACK_BOT_TOKEN|ADMIN_SECRET)\b/g },
]

function walkFiles(dir) {
  if (!fs.existsSync(dir)) return []
  const out = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...walkFiles(full))
    } else if (/\.(js|css|html|json|map)$/i.test(entry.name)) {
      out.push(full)
    }
  }
  return out
}

function main() {
  if (!fs.existsSync(DIST_DIR)) {
    console.error(`Build directory not found: ${DIST_DIR}. Run "npm run build" first.`)
    process.exit(1)
  }

  const indexHtmlPath = path.join(DIST_DIR, 'index.html')
  if (!fs.existsSync(indexHtmlPath)) {
    console.error('dist/index.html missing.')
    process.exit(1)
  }
  const indexHtml = fs.readFileSync(indexHtmlPath, 'utf8')
  if (!indexHtml.includes('http-equiv="Content-Security-Policy"')) {
    console.error('Conservative Content-Security-Policy meta tag missing from dist/index.html.')
    process.exit(1)
  }

  const files = walkFiles(DIST_DIR)
  const findings = []
  for (const file of files) {
    const content = fs.readFileSync(file, 'utf8')
    for (const { name, regex } of SECRET_PATTERNS) {
      regex.lastIndex = 0
      const matches = content.match(regex)
      if (matches) {
        findings.push({
          file: path.relative(DIST_DIR, file),
          name,
          count: matches.length,
        })
      }
    }
  }

  if (findings.length > 0) {
    console.error('Secret patterns detected in built frontend bundle:', findings)
    process.exit(1)
  }

  console.log(`Bundle secret scan passed across ${files.length} file(s); CSP meta verified.`)
}

main()
