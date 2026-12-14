// Variables used by Scriptable.
// icon-color: deep-blue; icon-glyph: clock;
// Средний виджет. В Parameter вставьте ключ из /widget.
const root = "https://hamamton.185.240.121.158.sslip.io"
const key = (args.widgetParameter || "").trim()
const w = new ListWidget()
w.setPadding(13, 16, 13, 16)
const bg = new LinearGradient()
bg.colors = [new Color("#172746"), new Color("#0C1424")]
bg.locations = [0, 1]
w.backgroundGradient = bg
const mint = "#77E4BF"
const muted = "#B3C5E8"

function line(value, size, color, bold = false) {
  const item = w.addText(value)
  item.font = bold ? Font.boldSystemFont(size) : Font.systemFont(size)
  item.textColor = new Color(color)
  item.lineLimit = 1
  item.minimumScaleFactor = 0.65
}

function clock(ms) {
  return new Date(ms + 3 * 3600000).toISOString().slice(11, 16)
}

function draw(data) {
  const current = data.current
  const next = data.upcoming
  const target = current ? current.end : next && next.start
  let label = data.name + "   /   " + data.date
  if (current) label += "    •    До конца №" + current.number + " в " + clock(target)
  else if (next) label += "    •    До начала в " + clock(target)
  line(label, 13, muted, true)
  w.addSpacer(3)
  if (!target) {
    line(data.available ? "Занятия закончились" : "Расписания пока нет", 21, "#FFFFFF", true)
    w.refreshAfterDate = new Date(Date.now() + 15 * 60000)
    return
  }
  const timer = w.addDate(new Date(target))
  timer.applyTimerStyle()
  timer.font = Font.boldSystemFont(30)
  timer.textColor = new Color(mint)
  w.refreshAfterDate = new Date(target + 1000)
  w.addSpacer(6)
  if (next) {
    const title = "Далее  №" + next.number + "    " + clock(next.start) + " – " + clock(next.end)
    line(title + (next.title ? "    " + next.title : ""), 13, muted, true)
    w.addSpacer(2)
    for (const text of next.lines) line(text, 15, "#FFFFFF", true)
  } else {
    line("Последнее занятие на сегодня", 15, "#FFFFFF", true)
  }
}

async function load() {
  if (!key) {
    line("Расписание", 23, mint, true)
    w.addSpacer(8)
    line("Получите ключ в боте через /widget", 14, "#FFFFFF")
    line("Вставьте его в Parameter виджета", 14, muted)
    return
  }
  const request = new Request(root + "/api/widget")
  request.headers = { Authorization: "Bearer " + key }
  request.timeoutInterval = 10
  try {
    const data = await request.loadJSON()
    if (request.response.statusCode !== 200) throw new Error()
    draw(data)
  } catch (_) {
    line("Расписание", 22, mint, true)
    w.addSpacer(8)
    const invalid = request.response && request.response.statusCode === 401
    line(invalid ? "Проверьте ключ из /widget" : "Нет связи с сервером", 16, "#FFFFFF")
    w.refreshAfterDate = new Date(Date.now() + 5 * 60000)
  }
}

await load()
Script.setWidget(w)
if (!config.runsInWidget) await w.presentMedium()
Script.complete()
