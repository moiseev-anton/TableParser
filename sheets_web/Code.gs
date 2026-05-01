function doGet(e) {
  const params = e?.parameter || {};
  const group = params.group || '';
  const teacher = params.teacher || '';
  const mode = params.mode || 'group';   // group или teacher

  const baseUrl = ScriptApp.getService().getUrl();

  // Главная страница выбора
  if (!group && !teacher) {
    const tpl = HtmlService.createTemplateFromFile('Dashboard');
    tpl.groups = getGroups();
    tpl.teachers = getTeachers();
    tpl.baseUrl = baseUrl;
    tpl.mode = mode;
    return tpl.evaluate()
      .setTitle('Расписание');
  }

  // Расписание группы
  if (group) {
    const tpl = HtmlService.createTemplateFromFile('Index');
    tpl.group = group;
    tpl.teacher = '';
    tpl.mode = 'group';
    tpl.data = getGroupedSchedule(group, 'group');
    tpl.baseUrl = baseUrl;
    return tpl.evaluate().setTitle(`Расписание — ${group}`);
  }

  // Расписание преподавателя
  if (teacher) {
    const tpl = HtmlService.createTemplateFromFile('Index');
    tpl.group = '';
    tpl.teacher = teacher;
    tpl.mode = 'teacher';
    tpl.data = getGroupedSchedule(teacher, 'teacher');
    tpl.baseUrl = baseUrl;
    return tpl.evaluate().setTitle(`Расписание — ${teacher}`);
  }
}

// Получение групп
function getGroups() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('Группы');
  const data = sheet.getRange('A2:C').getValues();
  const result = {};

  data.forEach(row => {
    const faculty = row[0] || "Без факультета";
    const group = row[2];
    if (!group) return;
    if (!result[faculty]) result[faculty] = [];
    result[faculty].push(group);
  });

  return result;
}

// Получение преподавателей, сгруппированных по первой букве
function getTeachers() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('Преподаватели');
  const data = sheet.getRange('B2:B').getValues().flat().filter(String);

  const result = {};
  data.sort().forEach(name => {
    const firstLetter = name.charAt(0).toUpperCase();
    if (!result[firstLetter]) result[firstLetter] = [];
    result[firstLetter].push(name);
  });
  return result;
}

// Универсальная функция получения расписания
function getGroupedSchedule(key, mode) {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('Уроки');
  const data = sheet.getDataRange().getValues();

  const tz = Session.getScriptTimeZone();

  // helper для нормальной даты
  const toKey = (date) => {
    return Utilities.formatDate(new Date(date), tz, 'yyyy-MM-dd');
  };

  // сегодня (в таймзоне скрипта)
  const today = new Date();
  const todayKey = toKey(today);

  // 7 дней начиная с сегодня
  const dates = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date();
    d.setDate(d.getDate() + i);
    dates.push(toKey(d));
  }

  // фильтрация
  const rows = data.slice(1).filter(r => {
    if (!r[1]) return false; // пустая пара

    const dateKey = toKey(r[0]);
    if (!dates.includes(dateKey)) return false;

    if (mode === 'group') {
      return r[6] == key;
    } else {
      return r[5] == key;
    }
  });

  // сортировка
  rows.sort((a, b) => {
    const d1 = new Date(a[0]);
    const d2 = new Date(b[0]);

    if (d1.getTime() === d2.getTime()) {
      return Number(a[1]) - Number(b[1]);
    }
    return d1 - d2;
  });

  // создаём пустые дни
  const result = {};
  dates.forEach(d => result[d] = {});

  // наполнение
  rows.forEach(r => {
    const dateKey = toKey(r[0]);
    const pair = r[1];

    if (!result[dateKey][pair]) {
      result[dateKey][pair] = [];
    }

    result[dateKey][pair].push({
      subject: r[3],
      teacher: r[5],
      group: r[6],
      room: r[8],
      subgroup: r[7],
      note: r[4],
      hour: r[2]
    });
  });

  // группировка по предмету
  Object.keys(result).forEach(date => {
    Object.keys(result[date]).forEach(pair => {

      const lessons = result[date][pair];
      const subjects = {};

      lessons.forEach(l => {
        const key = l.subject + '|' + (l.note || '');

        if (!subjects[key]) {
          subjects[key] = {
            subject: l.subject,
            note: l.note,
            rows: []
          };
        }

        subjects[key].rows.push({
          teacher: l.teacher,
          group: l.group,
          room: l.room,
          subgroup: l.subgroup,
          hour: l.hour
        });
      });

      result[date][pair] = Object.values(subjects);
    });
  });

  return result;
}