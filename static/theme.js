// Before the page is drawn, so that it doesn't flash in the wrong colours
try { document.documentElement.style.colorScheme = localStorage.getItem("colours") ?? ""; } catch { }
