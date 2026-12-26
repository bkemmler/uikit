// How each region writes dates and numbers (R14.52). The native program reads this file too (native/src/rules.rs):
// below "export default" only JSON. The first entry of a country stands for it: en-CH is shown like de-CH.
export default {
  "de-DE": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ",", "group": "." },
  "de-AT": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ",", "group": "\u00a0" },
  "de-CH": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ".", "group": "\u2019" },
  "fr-CH": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ",", "group": "\u00a0" },
  "it-CH": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ".", "group": "\u2019" },
  "fr-FR": { "date": "DD/MM/YYYY", "time": "HH:mm", "decimal": ",", "group": "\u00a0" },
  "it-IT": { "date": "DD/MM/YYYY", "time": "HH:mm", "decimal": ",", "group": "." },
  "es-ES": { "date": "DD/MM/YYYY", "time": "HH:mm", "decimal": ",", "group": "." },
  "nl-NL": { "date": "DD-MM-YYYY", "time": "HH:mm", "decimal": ",", "group": "." },
  "pl-PL": { "date": "DD.MM.YYYY", "time": "HH:mm", "decimal": ",", "group": "\u00a0" },
  "en-GB": { "date": "DD/MM/YYYY", "time": "HH:mm", "decimal": ".", "group": "," },
  "en-US": { "date": "MM/DD/YYYY", "time": "h:mm A", "decimal": ".", "group": "," },
  "iso": { "date": "YYYY-MM-DD", "time": "HH:mm", "decimal": ".", "group": "" }
}
