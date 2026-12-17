# Ilya HA Bridge

A private Home Assistant app (add-on) that lets the owner's own Home Assistant
read and organize files in the owner's own Google Drive.

**This app is for personal use by a single person (the repository owner) only.**
It is not offered to the public, it has no other users, and it does not sell,
share or transfer any data.

## What it does

- Lists and searches files in the owner's Google Drive.
- Reads the text of documents (Docs, Sheets, PDF) on request.
- For images and videos it returns only file names, dates and sizes – never the content.
- When write mode is allowed in Home Assistant, it can move, rename and organize
  files. Deleting only moves a file to the Drive trash; it never deletes permanently.

## Security – two independent layers

Access is limited to **reading** files and **organizing / deleting** them
(deleting always means moving to the Drive trash, which can be undone).
No change is ever made without passing both layers:

1. **Owner's approval.** The owner uses this app through his AI assistant (Claude).
   The assistant asks the owner and waits for his explicit approval before any
   change – and states clearly when an action cannot be undone.
2. **Read-only switch in Home Assistant.** The Home Assistant MCP server runs in
   read-only mode by default. In that mode every write request to this app is
   blocked by Home Assistant itself, regardless of any approval. Changes are
   possible only while the owner turns read-only mode off himself.

## Where data goes

Data is fetched directly from Google to the owner's Home Assistant server at home.
Nothing is stored by this app outside that server, and no data is sent to any
other service by the app.

## Privacy policy

See [PRIVACY.md](PRIVACY.md).

---

# Ilya HA Bridge (עברית)

אפליקציה פרטית ל-Home Assistant, שמאפשרת ל-Home Assistant של בעל המאגר לקרוא
ולסדר קבצים בגוגל דרייב שלו בלבד. לשימוש אישי של אדם אחד בלבד. אין משתמשים
נוספים, ואין מכירה, שיתוף או העברה של מידע. מדיניות הפרטיות: [PRIVACY.md](PRIVACY.md).

**אבטחה בשתי שכבות נפרדות.** הגישה מוגבלת לקריאה ולסידור ומחיקה של קבצים
(מחיקה היא תמיד העברה לפח, שאפשר לשחזר ממנו). שום שינוי לא מתבצע בלי שתי השכבות:

1. **אישור הבעלים.** העוזר (Claude) שואל ומחכה לאישור מפורש לפני כל שינוי,
   ומציין בבירור כשפעולה אינה הפיכה.
2. **מתג קריאה בלבד ב-Home Assistant.** שרת ה-MCP של Home Assistant פועל כברירת
   מחדל במצב קריאה בלבד, ובמצב הזה Home Assistant עצמו חוסם כל בקשת כתיבה,
   בלי קשר לאישור. שינויים אפשריים רק כשהבעלים מכבה את המצב הזה בעצמו.
