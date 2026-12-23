$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pptx = Join-Path $root 'AI-анализатор-встреч-PRO.pptx'
$pdf = Join-Path $root 'AI-анализатор-встреч-PRO.pdf'
$preview = Join-Path $root 'preview'
New-Item -ItemType Directory -Force -Path $preview | Out-Null

function Rgb([int]$r,[int]$g,[int]$b) { return $r + 256*$g + 65536*$b }
$navy = Rgb 18 35 58; $blue = Rgb 40 93 232; $slate = Rgb 74 91 113
$muted = Rgb 118 133 151; $white = Rgb 255 255 255; $pale = Rgb 242 246 252
$app = New-Object -ComObject PowerPoint.Application
$deck = $null
try {
    $deck = $app.Presentations.Add(0)
    $deck.PageSetup.SlideWidth = 960; $deck.PageSetup.SlideHeight = 540
    function Shape($slide, $x, $y, $w, $h, $fill) {
        $s=$slide.Shapes.AddShape(1,$x,$y,$w,$h); $s.Fill.ForeColor.RGB=$fill; $s.Line.Visible=0; return $s
    }
    function Text($slide, $text, $x, $y, $w, $h, $size, $color, $bold=$false) {
        $s=$slide.Shapes.AddTextbox(1,$x,$y,$w,$h); $s.TextFrame.MarginLeft=0; $s.TextFrame.MarginRight=0
        $s.TextFrame.MarginTop=0; $s.TextFrame.MarginBottom=0; $s.TextFrame.WordWrap=-1
        $r=$s.TextFrame.TextRange; $r.Text=$text; $r.Font.Name='Arial'; $r.Font.Size=$size; $r.Font.Color.RGB=$color
        if ($bold) { $r.Font.Bold=-1 }; return $s
    }
    function Slide($title, $number) {
        $s=$deck.Slides.Add($deck.Slides.Count+1,12); $s.FollowMasterBackground=0; $s.Background.Fill.ForeColor.RGB=$white
        $null=Text $s $title 54 38 855 62 30 $navy $true
        $null=Text $s 'AI-АНАЛИЗАТОР ВСТРЕЧ' 54 510 360 15 9 $muted
        $null=Text $s ("{0:D2}" -f $number) 886 510 25 15 9 $muted
        return $s
    }
    function Para($slide,$heading,$body,$x,$y,$w) {
        $null=Text $slide $heading $x $y $w 32 19 $navy $true
        $null=Text $slide $body $x ($y+38) $w 95 16 $slate
    }
    function Pic($slide,$name,$x,$y,$w) {
        $p=Join-Path $root ('screenshots/' + $name)
        $s=$slide.Shapes.AddPicture($p,0,-1,$x,$y,-1,-1); $s.LockAspectRatio=-1; $s.Width=$w; return $s
    }

    $s=$deck.Slides.Add(1,12); $s.FollowMasterBackground=0; $s.Background.Fill.ForeColor.RGB=$navy
    $null=Shape $s 630 0 330 540 $blue
    $null=Text $s 'AI-анализатор встреч' 58 122 570 116 42 $white $true
    $null=Text $s "Запись превращается в расшифровку и рабочий конспект" 60 262 510 76 22 (Rgb 210 222 243)
    $null=Text $s 'ВСТРЕЧИ  /  ЛЕКЦИИ  /  ВЕБИНАРЫ' 60 453 480 24 13 (Rgb 180 201 237)
    $null=Text $s "01`n`nЗАПИСЬ`n`n02`n`nТЕКСТ`n`n03`n`nКОНСПЕКТ" 686 85 210 390 20 $white $true

    $s=Slide 'Содержание встречи остаётся доступным после звонка' 2
    Para $s 'Проблема' 'Решения и договорённости теряются в записи. Чтобы найти важный момент, приходится прослушивать её заново.' 58 139 385
    Para $s 'Результат' 'Участники получают расшифровку, краткое содержание, задачи и открытые вопросы в одной карточке.' 512 139 385
    $null=Shape $s 58 365 838 2 (Rgb 222 229 238)
    $null=Text $s 'Запись остаётся источником проверки: AI может ошибаться' 58 391 820 48 20 $blue $true

    $s=Slide 'От записи до конспекта за один запуск' 3
    $steps=@(@('01','Добавьте запись','С компьютера или по публичной ссылке Яндекс Диска'),@('02','Выберите параметры','Лекция или разговор, модель распознавания, тема'),@('03','Получите результат','Расшифровка и конспект сохраняются в истории'))
    for($i=0;$i -lt 3;$i++){ $x=58+292*$i; $null=Text $s $steps[$i][0] $x 132 90 45 30 $blue $true; Para $s $steps[$i][1] $steps[$i][2] $x 200 245 }
    $null=Text $s 'Статусы показывают получение файла, распознавание и анализ' 58 427 840 35 17 $slate

    $s=Slide 'Загрузка файла и выбор модели' 4
    $null=Pic $s '02-upload.png' 55 130 465
    Para $s 'Форматы' 'Видео MP4 и WebM, аудио M4A, MP3, WAV и другие.' 630 152 270
    Para $s 'Настройки' 'Выбор распознавания, темы терминов и типа записи. Можно приложить PDF со слайдами.' 630 282 270

    $s=Slide 'Импорт видео с Яндекс Диска' 5
    $null=Pic $s '01-cloud.png' 54 153 575
    Para $s 'Ссылка на файл' 'Откройте доступ по ссылке и вставьте её в приложение. OAuth для публичного файла не нужен.' 655 135 245
    Para $s 'Защита от повтора' 'Файл проверяется по контрольной сумме: повторный анализ готовой записи не запускается.' 655 295 245

    $s=Slide 'Конспект и расшифровка в одной карточке' 6
    $null=Pic $s '03-summary.png' 56 152 510
    Para $s 'Краткое содержание' 'Главные темы встречи доступны без повторного просмотра записи.' 612 135 290
    Para $s 'Рабочие пункты' 'Решения, задачи и открытые вопросы выводятся отдельными разделами.' 612 265 290
    $null=Text $s 'Скриншот реальной обработки учебного видео' 57 451 600 22 12 $muted

    $s=Slide 'Функции для работы с результатом' 7
    Para $s 'Стенограмма' 'Строгий текст, вычитка и варианты очистки, тайм-коды, переименование говорящих.' 58 135 380
    Para $s 'Документы' 'Выгрузка текста и DOCX. При наличии PDF слайды можно связать с текстом.' 510 135 380
    Para $s 'История' 'Сохранённые результаты, статус и доступная стоимость. Встречу можно удалить.' 58 306 380
    Para $s 'Термины' 'Словари для суда, информационной безопасности и работы с ИИ помогают нормализовать отдельные термины.' 510 306 380

    $s=Slide 'Где обрабатываются данные' 8
    Para $s 'Локальное распознавание' 'Whisper работает на компьютере. Аудио не передаётся облачному сервису распознавания.' 58 145 380
    Para $s 'Внешние модели' 'Для конспекта и необязательной вычитки текст отправляется LLM-провайдеру. Можно выбрать и облачное распознавание.' 510 145 380
    $null=Shape $s 58 347 838 99 $pale
    $null=Text $s 'Для полной локальной обработки можно добавить небольшую LLM через Ollama. Это доработка: сейчас конспект создаёт внешний провайдер. Для конфиденциальных записей выбирайте загрузку с компьютера.' 75 360 800 78 15 $navy

    $s=Slide 'Кому пригодится проект' 9
    Para $s 'Командам и руководителям' 'Фиксировать договорённости после рабочих встреч и быстро возвращаться к обсуждению.' 58 135 385
    Para $s 'Преподавателям и слушателям' 'Превращать лекции и вебинары в текст и конспекты со слайдами.' 510 135 385
    Para $s 'Консультантам и экспертам' 'Разбирать интервью и тематические обсуждения с учётом специальных терминов.' 58 304 385
    Para $s 'Юристам и специалистам ИБ' 'Работать с записями сложных обсуждений, проверяя выводы по исходной записи.' 510 304 385

    $s=Slide 'Начните с записи вашей встречи' 10
    $null=Text $s 'Загрузите файл или вставьте ссылку на Яндекс Диск' 58 143 820 95 32 $navy $true
    $null=Text $s 'Выберите модель, получите результат и проверьте важные выводы по записи.' 58 260 780 90 21 $slate
    $null=Shape $s 58 394 270 58 $blue
    $null=Text $s 'ГОТОВО К ДЕМОНСТРАЦИИ' 75 412 242 22 14 $white $true

    $deck.SaveAs($pptx,24)
    $deck.SaveAs($pdf,32)
    $deck.Export($preview,'PNG',1280,720)
    Write-Output "Saved $($deck.Slides.Count) slides: $pptx"
} finally {
    if ($deck) { $deck.Close() }
    $app.Quit()
}
