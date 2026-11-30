# Robotics Tournament · Raspberry Pi Zero

Код редактируется на ноутбуке, выполняется на Pi. Сеть и камера работают независимо от кода заезда. `app/main.py` — точка входа для задания, `app/robot/` — переиспользуемые модули камеры, предпросмотра и запуска.

## 1. Первый вход на Pi

Для чистой карты выберите **Raspberry Pi OS Lite (32-bit), Trixie** в Raspberry Pi Imager. Образ подходит и для первого Zero, и для Zero 2 W. Задайте пользователя, уникальный hostname (например, `robot-team`), SSH с публичным ключом ноутбука, страну Wi‑Fi и, если плата имеет Wi‑Fi, доступную сеть 2,4 ГГц для первоначальной установки пакетов. Существующую рабочую карту с Bookworm можно оставить, если SSH и нужная камера уже поддерживаются.

| Плата | Как подключиться |
| --- | --- |
| Zero / Zero v1.3 | По USB в режиме gadget. Для USB-камеры подключайтесь по сети через USB‑Ethernet или Wi‑Fi‑адаптер в режиме USB host, при необходимости через OTG-хаб. |
| Zero W / WH, Zero 2 W | По существующему Wi‑Fi 2,4 ГГц, по своей точке доступа или по USB gadget. |

Для USB gadget нужен **кабель с данными** в разъём **USB** рядом с HDMI. Trixie позволяет включить gadget при записи карты, если Imager показывает этот переключатель. На уже запущенной Trixie его можно включить через `sudo apt install rpi-usb-gadget`, `sudo rpi-usb-gadget on` и перезагрузку. В этом режиме разъём USB работает устройством, поэтому USB-камера в нём недоступна. CSI-камера использует отдельный разъём. У Zero с разъёмом CSI нужен узкий шлейф для Zero. Pi по USB может определяться по `robot-team.local` или по резервному адресу `10.12.194.1`, если на ноутбуке нет Internet Connection Sharing. Для первого `apt` на Zero без Wi‑Fi настройте раздачу интернета с ноутбука по USB либо временно используйте USB‑Ethernet. [Модели Zero](https://www.raspberrypi.com/documentation/computers/zero.html) · [USB gadget](https://www.raspberrypi.com/news/usb-gadget-mode-in-raspberry-pi-os-ssh-over-usb/) · [Первоначальная настройка](https://www.raspberrypi.com/documentation/computers/getting-started.html)

На ноутбуке нужны Bash, OpenSSH и rsync. Добавьте в `~/.ssh/config` (имя пользователя замените своим).

```sshconfig
Host robot-pi
    HostName robot-team.local
    User robot

Host robot-usb
    HostName 10.12.194.1
    User robot

Host robot-wifi
    HostName 10.77.0.1
    User robot
```

```bash
ssh robot-pi
```

Для альтернативного адреса задайте `export ROBOT_HOST=robot-usb` в терминале ноутбука. Его же использует rsync. Сменить адрес можно через `ROBOT_HOST=robot-wifi ./robotctl doctor`. `./robotctl doctor` работает сразу после подключения по SSH. Он показывает модель, интерфейсы, камеры, GPIO и доступные модули Python.

## 2. Установка и первый прогон

Выполните из корня проекта на ноутбуке.

```bash
ssh -t robot-pi 'sudo apt-get update && sudo apt-get install -y rsync'
./robotctl deploy
./robotctl setup csi
./robotctl doctor
./robotctl run
```

В первой строке подставьте тот же SSH-алиас, который выбрали для `ROBOT_HOST`. Для USB-камеры используйте `./robotctl setup usb`. Установка добавляет системный OpenCV с GUI, зависимости камеры, инструменты диагностики и пользовательский сервис. Пробная программа пишет сообщение о старте и ждёт `Ctrl+C`. После установки просмотр, деплой и запуск работают по локальной сети или USB без интернета. [ПО камеры Raspberry Pi](https://www.raspberrypi.com/documentation/accessories/camera-software.html)

## 3. Сеть самой платы

На плате с Wi‑Fi и NetworkManager создайте профиль точки доступа. В примере `Team42` — уникальный SSID, `wlan0` — интерфейс, `6` — канал 2,4 ГГц. Команда принимает каналы 1, 6 и 11. Пароль WPA2 запрашивается интерактивно.

```bash
./robotctl hotspot prepare Team42 wlan0 6
ROBOT_HOST=robot-usb ./robotctl hotspot up
```

`prepare` только сохраняет профиль. `up` переключает выбранный Wi‑Fi-интерфейс в режим точки доступа, поэтому запускайте его через USB или с локальной консоли (`~/robot/current/pi/hotspot up`). Подключите ноутбук к `Team42`, затем выполните `ROBOT_HOST=robot-wifi ./robotctl doctor`. Плата выдаёт адреса по DHCP, доступна по `10.77.0.1` и поднимает локальную сеть без роутера.

`./robotctl hotspot auto` включает выбор этого профиля при загрузке, `manual` убирает автоподключение. Для выключения активной точки с USB или консоли сначала выполните `manual`, затем `down`. Если модель без Wi‑Fi, точке нужен внешний адаптер с поддержкой AP. [NetworkManager](https://networkmanager.dev/docs/api/latest/nm-settings-nmcli.html)

## 4. Камера и OpenCV

| Команда на ноутбуке | Что делает |
| --- | --- |
| `./robotctl view` | Открывает настоящее окно OpenCV на ноутбуке. `q` или Esc закрывает, `s` сохраняет показанный кадр. |
| `./robotctl preview` | Через SSH-туннель показывает кадры на [127.0.0.1:8765](http://127.0.0.1:8765/). Остановка через `Ctrl+C`. |
| `./robotctl snapshot` | Сохраняет JPEG на Pi. |
| `./robotctl record --seconds 10` | Сохраняет короткий ролик MJPEG AVI на Pi. |
| `./robotctl pull` | Копирует снимки и ролики с Pi в `captures/` на ноутбуке. |
| `./robotctl gui` | Запускает ваш `main.py` с X11 для собственных вызовов `cv2.imshow`. |
| `./robotctl calibrate` | Показывает исходник и HSV-маску с ползунками. `s` сохраняет пороги в `config/hsv.json`. |

Для `view`, `gui` и `calibrate` на ноутбуке нужен работающий X-сервер (включая XWayland в Linux или XQuartz на macOS) и `xauth`. Команды используют доверенный X11 forwarding `ssh -Y` к своей Pi. В своём цикле вызывайте `cv2.waitKey(1)` после `imshow`. Если X11 недоступен или на выбранной сети окна тормозят, есть режим `preview`. Сервер MJPEG слушает только loopback Pi. Для браузера на ноутбуке используется SSH, открывать порт на роботе не требуется. При занятом порте ноутбука задайте `ROBOT_PREVIEW_PORT=8877`. [SSH X11 forwarding](https://man.openbsd.org/ssh)

```bash
./robotctl preview --source usb --device /dev/video0
./robotctl view --source synthetic
./robotctl snapshot --source usb --mode processed
./robotctl preview --source file --file 'captures/ваш-ролик.avi' --fps 4
```

По умолчанию камера — CSI через Picamera2, USB использует V4L2. Начальные настройки — 320×240 и 8 кадров/с, USB-камера может выбрать ближайший доступный режим. `--mode raw` показывает исходник, `processed` — кадр после `process_frame()`, `both` — их рядом. В примере обработка находит контуры. Для собственного браузерного вывода импортируйте `Preview` из `robot.preview`, используйте `with Preview() as preview:` и передавайте нужный кадр в `preview.publish(frame)`. Откройте туннель отдельной командой `ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 robot-pi`.

Для детекции цвета загрузите `config/hsv.json` через `json.load()` и передайте его поля `lower` и `upper` в `robot.vision.color_mask(frame, lower, upper)`. Для красного можно поднять нижнюю границу H выше верхней. Тогда маска захватит оба края диапазона 0–179.

Основная программа и отдельная диагностика камеры запускаются по очереди. Если работает сервис, выполните `./robotctl stop` перед отладкой. Для прогона без Pi можно запустить `cd app && python3 -m robot.camera_cli preview --source synthetic` на ноутбуке с установленным OpenCV.

## 5. Рабочий цикл и файлы

```bash
./robotctl deploy
./robotctl run                   # перед передачей аргументов можно добавить --help
./robotctl start                 # headless, под обычным пользователем
./robotctl status
./robotctl logs
./robotctl stop
```

`deploy` активирует версию только после завершения загрузки. Уже запущенный процесс продолжает выполнять свою версию до остановки. Чтобы применить изменения к сервису, выполните `./robotctl restart`. Для отката — `./robotctl rollback`, затем перезапуск, если сервис работал. `./robotctl version` показывает выбранную версию. Прошлые версии остаются в `releases/` для отката.

На плате всё, что нужно самой программе, имеет фиксированное место.

| Путь на Pi | Назначение |
| --- | --- |
| `~/robot/current/app/` | Рабочая папка для ручного запуска и сервиса. В ней доступны и файлы кода, и указанные ниже каталоги. |
| `~/robot/config/` | Полевые параметры, калибровки и своя команда запуска. В Python, например, `open("config/calibration.json")`. |
| `~/robot/data/` | Состояние программы, сохранённые результаты. Из кода доступно как `data/`. |
| `~/robot/captures/` | Снимки и видео. Из кода доступно как `captures/`. |
| `~/robot/logs/robot.log` | Вывод сервиса. Просмотр через `./robotctl logs`. |
| `~/robot/.venv/` | Необязательное окружение. Запуск автоматически добавляет его `bin` в PATH. |

Каталоги данных и venv общие для всех версий. Кладите в `app/` на ноутбуке файлы, которые должны версионироваться вместе с кодом. Для библиотек, которых нет в apt, можно создать на Pi окружение командой `python3 -m venv --system-site-packages ~/robot/.venv`. Это сохраняет доступ к системным `cv2` и `picamera2`.

### Своя команда и кнопка старта

Создайте на Pi файл `~/robot/config/run.sh`. Он выполняется Bash из рабочей папки приложения. По умолчанию команда запуска — `python3 main.py`.

```bash
#!/usr/bin/env bash
exec python3 -m my_program --config config/calibration.json "$@"
```

Для готовой заготовки кнопки замените строку запуска на `exec python3 main.py --start-pin 17 "$@"`. Здесь **17 — пример номера BCM**. Подключайте выбранный GPIO кнопкой к GND. Используется внутренняя подтяжка, программа ждёт нового нажатия после запуска. При подключении реальной периферии подставьте проверенный пин по вашей схеме.

Автозапуск сервиса при включении Pi можно добавить после стендового прогона. Команды на самой Pi.

```bash
systemctl --user enable robot.service
sudo loginctl enable-linger "$(id -un)"
```

## Перед выездом

- На реальной плате проверьте SSH, питание, камеру, сохранение кадра и подключение после перезагрузки. Для обычного Zero начните с `--mode raw --fps 4`, затем поднимайте частоту по замеру.
- Скачайте системные и Python-зависимости заранее. Проверьте запуск и обновление кода на отдельной сети при выключенном интернете.
- Сверьте закрытый регламент перед запуском. В открытом указаны камера или два датчика цвета, минимум два датчика расстояния и отдельный элемент запуска. Возможность пользоваться Wi‑Fi и живым видео во время заезда определяется правилами конкретного задания.
