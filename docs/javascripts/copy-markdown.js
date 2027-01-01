/**
 * Copies the Markdown of the page instead of opening it.
 *
 * The text is handed to the clipboard as a promise because Safari only accepts
 * a write started inside the click. When anything fails, the link is followed.
 */
document.addEventListener("click", async (event) => {
  const link = event.target.closest("a[data-copy-markdown]")
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return
  event.preventDefault()
  try {
    const text = fetch(link.href).then((response) => {
      if (!response.ok) throw new Error(String(response.status))
      return response.text()
    })
    if (window.ClipboardItem) {
      const blob = text.then((body) => new Blob([body], { type: "text/plain" }))
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })])
    } else {
      await navigator.clipboard.writeText(await text)
    }
    alert$.next(link.dataset.copyMarkdown)
  } catch {
    window.location.assign(link.href)
  }
})
