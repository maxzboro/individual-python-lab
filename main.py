import PySide6.QtWidgets as pswidg
from PySide6.QtGui import Qt, QActionGroup, QAction
from PySide6.QtCore import QTimer, QThreadPool
import serial
from serial.tools.list_ports import comports
import queue
from globals import *
from tools import *
import struct
import colorsys
import csv
import json
from os import getcwd
from copy import deepcopy

class MainWindow(pswidg.QMainWindow):
    """This class controls the main window and handles the application's entire lifecycle. Needs no arguments."""
    def __init__(self) -> None:
        super().__init__()

        # Serial port instance and control
        self.serial = serial.Serial()
        self.commandQueue = queue.Queue() # to prevent race conditions such as trying to change the port during a read
        self.separator = ' '
        self.encoding = 'ascii'
        self.isBinaryMode = False
        self.binFormat = list('dddd')
        self.endianness = 'Native'
        self.customBaudrate = 9600
        # UARTWorker commands (the $ prefix is used because there are no dollar signs in COM names)
        # ---
        # $CLOSE - close the serial connection;
        # $QUIT - the application is being closed, time to leave;
        # anything else - tries to connect to that port with the given parameters.

        self.dataQueue = queue.Queue() # to prevent the UARTWorker raising RuntimeErrors due to the widget already being destroyed
        self.curtool = None # window handle stubs, to be later destroyed by cleanup when exiting the program
        self.cwindow = None
        self.fmtEditor = None
        self.rateDiag = None
        self.fltEditor = None
        self.csvdiag = None

        self.setWindowTitle("Multichannel Experimental Data Reader")
        primaryContainer = pswidg.QWidget()
        primaryLayout = pswidg.QVBoxLayout(primaryContainer)
        primaryLayout.setAlignment(Qt.AlignmentFlag.AlignTop)

        menubar = self.menuBar()
        fileMenu = menubar.addMenu('Файл')
        uartMenu = menubar.addMenu('UART')
        toolsMenu = menubar.addMenu('Інструменти')

        fileMenu.addAction("Зберегти сигнали").triggered.connect(self.saveSignalData)
        fileMenu.addAction("Зберегти фільтри").triggered.connect(self.saveFilterConfigs)
        fileMenu.addAction("Завантажити сигнали").triggered.connect(self.loadSignalData)
        fileMenu.addAction("Завантажити фільтри").triggered.connect(self.loadFilterConfigs)

        toolsMenu.addAction("Курсори").triggered.connect(self.summonCursorTool) # Cursor picker and analyzer tool
        toolsMenu.addAction("Фільтри").triggered.connect(self.summonFilterTool) # Data filtering tool

        fileMenu.addAction('Вийти').triggered.connect(self.close)

        # The UARTGen dict is as follows: Submenu name: (possible values, among which is the default)
        # Items that start with asterisks are set to be default.
        # Fun fact: the previous implementation used up twice as much lines of code and was more confusing to maintain.
        self.uartConfigs: dict[str, QActionGroup] = {}

        self.filterComponents: list[list[Filter]] = [ # first index - channel index, second index - filter index
            [Filter(), Filter(), Filter()],
            [Filter(), Filter(), Filter()],
            [Filter(), Filter(), Filter()],
            [Filter(), Filter(), Filter()],
        ]
        self.filterCompositions = ['','','','']
        self.filterPlots: list[list[pqtg.PlotDataItem]] = [
            [],[],[],[] # updated by filter compositions
        ]

        uartgen_dict = {
            'Port': ('*'+DISCONNECT_LITERAL, TESTING_LITERAL),
            'Baudrate': ('50', '75', '110', '134', '150', '200', '300', '600', '1200', '1800', \
            '2400', '4800', '*9600', '19200', '28800', '38400', '57600', '76800', \
            '115200', '230400', '460800', '576000', '921600'),
            'Data bits': ('*8','7','6','5'),
            'Parity': ('*None', 'Even', 'Odd', 'Mark', 'Space'),
            'Stop bits': ('*1', '2', '1.5'),
            'Channels': ('*1', '2', '3', '4')
        }

        self.channelTriggers: list[QAction] = [] # For automatic channel expansion/contraction

        self.portSubmenu: pswidg.QMenu = None
        self.disconnTrigger: QAction = None # For automatic disconnect

        for key in uartgen_dict:
            ag = QActionGroup(self)
            ag.setExclusive(True)
            submenu = uartMenu.addMenu(key)
            if(key == 'Port'): 
                self.portSubmenu = submenu

            for item in uartgen_dict[key]:
                action = submenu.addAction(item.replace('*', ''))
                if item == '*'+DISCONNECT_LITERAL: self.disconnTrigger = action
                action.setCheckable(True)
                ag.addAction(action)
                if item[0] == '*': action.setChecked(True)
                if(key == 'Channels'):
                    self.channelTriggers.append(action)

            self.uartConfigs[key] = ag
            ag.triggered.connect(self.updateChannelLayout if key=='Channels' else self.setUART)

        # Format setter
        setFormat = uartMenu.addAction('Задати формат...')
        setFormat.triggered.connect(self.summonFormatEditor)
        setCustomBaud = uartMenu.addAction('Нестандартний бодрейт...')
        setCustomBaud.triggered.connect(self.setBaudrateDialog)

        # Grid layout for channels
        channels = pswidg.QWidget()
        self.channelsLayout = pswidg.QGridLayout(channels)

        self.channelComponents = [] # used for later data retrieval

        primaryLayout.addWidget(channels)

        self.setCentralWidget(primaryContainer)
        self.createChannel(0)

        self.status = pswidg.QStatusBar(self) # For displaying warning messages
        self.status.setSizeGripEnabled(False)
        self.setStatusBar(self.status)

        # Port list refresher
        self.refreshTimer = QTimer(self)
        self.refreshTimer.setInterval(100)
        self.refreshTimer.timeout.connect(self.refreshUART)
        self.refreshTimer.start()

        # UART communication handler thread
        self.threadPool = QThreadPool(self)
        self.UARTWorker = UARTWorker(self)
        self.threadPool.start(self.UARTWorker)

        # Data pull timer (timers terminate together with the MainWindow, so no RuntimeErrors occur)
        self.dataPullTimer = QTimer(self)
        self.dataPullTimer.setInterval(5)
        self.dataPullTimer.timeout.connect(self.pullData)
        self.dataPullTimer.start()

    def summonFormatEditor(self) -> None:
        """Summons the format editor window."""
        self.fmtEditor = FormatEditor(self)
        self.fmtEditor.show()

    def setBaudrateDialog(self) -> None:
        """Summons the set baudrate dialog."""
        self.rateDiag = TextInputDialog(self, 'customBaudrate', "Введіть бодрейт", \
                                        "Введіть швидкість передачі даних", numtype='n',\
                                        default=str(self.customBaudrate), after=self.setBaudrateAfter)
        self.rateDiag.show()

    def setBaudrateAfter(self) -> None:
        """Executed by the set baudrate dialog, to apply the changes."""
        self.uartConfigs['Baudrate'].checkedAction().setChecked(False) # if no actions are checked, this tells the prog to override baudrate
        self.setUART()

    def pullData(self) -> None:
        """Pull all data from the data queue and invoke channel update routines."""
        while not self.dataQueue.empty():
            databytes = self.dataQueue.get_nowait()
            sep = self.separator
            try:
                nChannels = len(self.channelComponents)
                if self.isBinaryMode:
                    fmt = ENDIAN_DICT[self.endianness]
                    for x in self.binFormat[:nChannels]:
                        fmt+=x
                    dataIn = struct.unpack(fmt, databytes)
                else:
                    dataIn = str(databytes, encoding=self.encoding).split(sep if sep else ' ')

                for i in range(min(len(dataIn), nChannels)):
                    try:
                        inputRaw = float(dataIn[i]) # to raise ValueError as early as possible in case of wrong data
                        self.channelComponents[i]['data'] = np.append(self.channelComponents[i]['data'], inputRaw)
                        self.updateChannelData(i)
                        self.status.showMessage('Дані прийнято без помилок.')
                    except ValueError:
                        self.status.showMessage(f'⚠️ Некоректні параметри або дані на вході каналу №{i+1}: {dataIn[i]}')

                if(len(dataIn)>nChannels):
                    self.status.showMessage(f'Забагато даних на вході, відображаються {nChannels}/{len(dataIn)} каналів.')
            except UnicodeDecodeError:
                self.status.showMessage(f'⚠️ Неможливо декодувати символи.')
            except LookupError:
                self.status.showMessage(f'⚠️ Некоректне кодування.')
            except struct.error:
                self.status.showMessage(f'⚠️ Сигнал не є відповідним формату, заданому в налаштуваннях.')
    
    def updateChannelData(self, i: int) -> None:
        """Updates the given channel's data graph."""
        if i >= len(self.channelComponents): return
        size = len(self.channelComponents[i]['data'])
        if size == 0: return
        scaling = self.channelComponents[i]['scale']
        zeroOffset = self.channelComponents[i]['zeroOffset']

        # xAxis = [x/(self.channelComponents[i]['discr'] if self.channelComponents[i]['discr'] else 1) for x in range(len(self.channelComponents[i]['data']))]
        safeDiscr = self.channelComponents[i]['discr'] if self.channelComponents[i]['discr'] else 1
        
        xAxis = np.linspace(0, (size-1)/safeDiscr, size)
        yAxis = self.channelComponents[i]['data']*scaling+zeroOffset

        nComps = len(tuple(filter(None, self.filterCompositions[i].split('\n'))))

        # creating additional plots, probably wont lag cause it is done rarely
        if nComps>len(self.filterPlots[i]):
            for j in range(len(self.filterPlots[i]), nComps):
                colArr = np.array(colorsys.hsv_to_rgb(j/6%1, 1, 1))
                col = pqtg.mkPen(colArr*255) # eye blesser
                self.filterPlots[i].append(self.channelComponents[i]['graph'].plot(np.empty(0), np.empty(0), pen=col, name=f'Композиція {j}'))

        elif nComps<len(self.filterPlots[i]):
            for j in range(nComps, len(self.filterPlots[i])):
                self.channelComponents[i]['legend'].removeItem(self.filterPlots[i][nComps])
                self.filterPlots[i][nComps].clear()
                del self.filterPlots[i][nComps]

        for index, composition in enumerate(self.filterCompositions[i].split('\n')):
            if(not composition): continue
            yAxisFiltered = yAxis
            for filter_ in composition.upper():
                yAxisFiltered = self.filterComponents[i][ord(filter_)-65].applyFilter(yAxisFiltered, safeDiscr)
            self.filterPlots[i][index].setData(xAxis, yAxisFiltered)

        maxtime = (size-1)/self.channelComponents[i]['discr']

        tw0 = process_time_window(self.channelComponents[i]['timeWindow0'], maxtime)
        tw1 = process_time_window(self.channelComponents[i]['timeWindow1'], maxtime)
        self.channelComponents[i]['line'].getViewBox().setXRange(tw0, tw1)

        self.channelComponents[i]['line'].setData(xAxis, yAxis)

    def updateChannelLayout(self) -> None:
        """Expands or contracts the number of channels to match the amount required."""
        required = int(self.uartConfigs['Channels'].checkedAction().text())
        current = len(self.channelComponents)

        if(current > required):
            for i in range(required, current): # clean up excess channel components
                self.channelComponents[i]['widget'].deleteLater()
            for i in range(required, current): # destroy excess slots
                del self.channelComponents[required]
        elif(required > current):
            for i in range(current, required):
                self.createChannel(i) # create appropriate channels

    def createChannel(self, ident: int) -> None:
        """Spawns a new channel widget with the given identifier, and adds it to the grid."""
        comp = pswidg.QWidget()
        VBLayout = pswidg.QVBoxLayout(comp)
        title = pswidg.QWidget()
        titleHBox = pswidg.QHBoxLayout(title)
        chName = pswidg.QLabel(f'Канал №{ident+1}')
        chName.setFont(importantFont)
        graph = pqtg.PlotWidget()
        graph.setLabel('left', 'Величина, од.')
        graph.setLabel('bottom', 'Час, сек.')
        graph.showGrid(True, True)
        legend = graph.addLegend()
        line = graph.plot(np.empty(0), np.empty(0), name='Дані')
        cur1 = graph.plot(np.empty(0), np.empty(0), symbol='t', name='Курсор 1')
        cur2 = graph.plot(np.empty(0), np.empty(0), symbol='s', name='Курсор 2')
        line.setSkipFiniteCheck(True) # It is highly doubtful that a device (e.g. a sensor) will give NaN or inf data
        cur1.setSkipFiniteCheck(True)
        cur2.setSkipFiniteCheck(True)

        configSummoner = pswidg.QPushButton("Налаштувати...")
        configSummoner.setFixedWidth(INPUT_FIELDS_W*2)
        configSummoner.clicked.connect(lambda: self.summonConfig(ident))

        # integration
        titleHBox.addWidget(chName)
        titleHBox.addWidget(configSummoner)
        VBLayout.addWidget(title)
        VBLayout.addWidget(graph)

        self.channelsLayout.addWidget(comp, ident//2, ident%2) # positioning
        compdict = {
            "widget": comp,
            "chName": chName,
            "discr": 10.0,
            "scale": 1.0,
            "zeroOffset": 0.0,
            "unit": "од.",
            "graph": graph,
            "line": line,
            "data": np.ndarray((0)),
            "timeWindow0": 0.0,
            "timeWindow1": None,
            "cur1": cur1,
            "cur2": cur2,
            "legend": legend,
            "overrideX": False
        }
        line.getViewBox().register(f'Канал №{ident+1}')
        self.channelComponents.append(compdict)

    def summonConfig(self, channel: int) -> None:
        """Summons a config window for a given channel."""
        self.cwindow = ConfigWindow(self, channel)
        self.cwindow.show()

    def summonCursorTool(self) -> None:
        self.curtool = CursorTool(self)
        self.curtool.show()

    def summonFilterTool(self) -> None:
        self.fltEditor = FilterTool(self)
        self.fltEditor.show()

    def refreshUART(self) -> None:
        """Updates the portCBox combobox to reflect the amount of UARTs available."""
        uarts = [DISCONNECT_LITERAL, TESTING_LITERAL]
        currentPort = self.uartConfigs['Port'].checkedAction().text()

        for port in comports():
            uarts.append(port.name)
        
        present = [] # uarts currently present

        for port in self.uartConfigs['Port'].actions():
            present.append(port.text())

        to_remove = set(present)-set(uarts) # using sets prevents entry duplication
        to_add = set(uarts)-set(present)

        for port in self.uartConfigs['Port'].actions():
            port_name = port.text()
            if port_name in to_remove:
                if port_name == currentPort:
                    self.disconnTrigger.trigger()
                self.uartConfigs['Port'].removeAction(port)
                self.portSubmenu.removeAction(port)

        for port_name in sorted(to_add): # for aesthetic purposes
            port = self.portSubmenu.addAction(port_name)
            port.setCheckable(True)
            self.uartConfigs['Port'].addAction(port)

    def setUART(self) -> None:
        """Sends appropriate commands to the UARTWorker to update its config."""
        port = self.uartConfigs['Port'].checkedAction().text()
        if self.uartConfigs['Baudrate'].checkedAction():
            baudrate = self.uartConfigs['Baudrate'].checkedAction().text()
            self.customBaudrate = int(baudrate)
        else:
            baudrate = self.customBaudrate
        nBits = self.uartConfigs['Data bits'].checkedAction().text()
        stopbits = self.uartConfigs['Stop bits'].checkedAction().text()
        parityMap = {
            "None" : serial.PARITY_NONE,
            "Even": serial.PARITY_EVEN,
            "Odd": serial.PARITY_ODD,
            "Mark": serial.PARITY_MARK,
            "Space": serial.PARITY_SPACE
        }

        if port == DISCONNECT_LITERAL:
            self.commandQueue.put_nowait('$CLOSE')
        else:
            self.commandQueue.put_nowait(f'{port} {baudrate} {nBits} {parityMap[self.uartConfigs['Parity'].checkedAction().text()]} {stopbits}')

    def closeEvent(self, event):
        self.commandQueue.put_nowait('$QUIT')
        for win in [self.curtool,self.cwindow,self.fmtEditor,self.rateDiag,self.fltEditor,self.csvdiag]:
            if win: win.close()
        return super().closeEvent(event)

    def saveSignalData(self):
        fileName = pswidg.QFileDialog.getSaveFileName(self, "Зберегти сигнали", getcwd(), "Таблиця CSV (*.csv)")[0]
        if not fileName: return
        self.csvdiag = CSVDataFmtDialog(self, fileName, True)
        self.csvdiag.show()

    def finalizeSavingData(self, *, name: str, sep: str, times_pos: list, datas_pos: list):
        with open(name, 'w') as file:
            writer = csv.writer(file, lineterminator='\n', delimiter=sep)
            labels = ['']*2*len(times_pos)

            for j in range(len(times_pos)):
                labels[times_pos[j]] = f'Time {j+1}'

            for j in range(len(datas_pos)):
                labels[datas_pos[j]] = f'Channel {j+1}'

            writer.writerow(labels)

            max_len = max(map(lambda x: len(x['data']), self.channelComponents))

            datas = np.zeros((len(self.channelComponents)*2, max_len))
            for j in range(len(times_pos)):
                comp = self.channelComponents[j]
                times = np.round(np.linspace(0, (len(comp['data'])-1)/comp["discr"], max_len), 6)
                datas[times_pos[j]] = times

            for j in range(len(datas_pos)):
                comp = self.channelComponents[j]
                data = comp['data'].copy()
                data.resize(max_len)
                datas[datas_pos[j]] = data

            writer.writerows(datas.T)
    
    def saveChannelConfig(self, i: int):
        fileName = pswidg.QFileDialog.getSaveFileName(self, "Зберегти налаштування каналів", getcwd(), "Файл JSON (*.json)")[0]
        if not fileName: return
        configdict = {}
        configdict['chName'] = self.channelComponents[i]['chName'].text()

        for key,value in self.channelComponents[i].items():
            if isinstance(value, (type(None), float, str)):
                configdict[key] = value

        with open(fileName, 'w') as file:
            json.dump(configdict, file, indent=4)

    def saveFilterConfigs(self):
        # Dict structure: channel1: {A: {}, B: {}, C: {}}
        fileName = pswidg.QFileDialog.getSaveFileName(self, "Зберегти налаштування фільтрів", getcwd(), "Файл JSON (*.json)")[0]
        if not fileName: return
        superdict = {}
        for i in range(len(self.channelComponents)):
            filtersdict = {}
            for j in range(len(self.filterComponents[i])):
                filtersdict[chr(j+65)] = self.filterComponents[i][j].argdict
                filtersdict[chr(j+65)]["type"] = self.filterComponents[i][j].type
            superdict[f'channel{i+1}'] = filtersdict
        
        with open(fileName, 'w') as file:
            json.dump(superdict, file, indent=4)
    
    def loadChannelConfig(self, i: int):
        fileName = pswidg.QFileDialog.getOpenFileName(self, "Завантажити налаштування каналів", getcwd(), "Файл JSON (*.json);;Всі файли (*.*)")[0]
        if not fileName: return
        with open(fileName, 'r') as file:
            try:
                configdict = json.load(file)
            except json.decoder.JSONDecodeError:
                pswidg.QMessageBox.critical(self, "Помилка", "Це не валідний файл JSON.")
                return

        resetdict = {} # For rolling back any changes in case of failure
        resetname = self.channelComponents[i]['chName'].text()

        for key, value in self.channelComponents[i].items():
            if isinstance(value, (type(None), float, str)): # cловник ще містить посилання на об'єкти PySide6, вони не потрібні тут
                try:
                    resetdict[key] = value
                    assert type(self.channelComponents[i][key]) == type(configdict[key])
                    self.channelComponents[i][key] = configdict[key]
                    self.channelComponents[i]['chName'].setText(configdict['chName'])
                except (KeyError, AssertionError):
                    for key in resetdict:
                        self.channelComponents[i][key] = resetdict[key]
                        self.channelComponents[i]['chName'].setText(resetname)
                    pswidg.QMessageBox.critical(self, "Помилка", "Файл конфігурації не є відповідним до формату налаштувань каналу.\nМоже, це налаштування фільтрів?")
                    return


    def loadSignalData(self):
        fileName = pswidg.QFileDialog.getOpenFileName(self, "Завантажити сигнали", getcwd(), "Таблиця CSV (*.csv);;Всі файли (*.*)")[0]
        if not fileName: return

        try: # Autopilot opening files
            with open(fileName, 'r') as file:
                sample = file.read(4096) # this is an arbitrary value
                dialect = csv.Sniffer().sniff(sample)
                reader = csv.reader(file, dialect)
                file.seek(0)
                firstline = next(reader)
                inferred_n_data = len(firstline) // 2

            self.channelTriggers[inferred_n_data-1].trigger()

            if inference := infer_times_and_chans(firstline):
                self.finalizeLoadingData(name=fileName, sep=dialect.delimiter, times=inference[0], datas=inference[1])
                return

        except csv.Error:
            pass

        self.csvdiag = CSVDataFmtDialog(self, fileName)
        self.csvdiag.show()

    def finalizeLoadingData(self, *, name: str, sep: str, times: list, datas: list):
        csvTable = []
        lineno = 1
        with open(name, 'r') as file:
            reader = csv.reader(file, delimiter=sep)
            for row in reader:
                try:
                    if len(row)<2: raise ValueError
                    if row[0][0].isalpha(): continue # to skip labels
                    csvTable.append(list(map(float, row)))
                    lineno += 1
                except ValueError:
                    pswidg.QMessageBox.critical(self, "Помилка", f"""Виникла помилка під час відкриття файлу.
Впевніться, що дані не є пошкодженими.
Номер проблемного рядка: {lineno}""")
                    return # Prevents broken data from ever reaching our system

        csvArray = np.asarray(csvTable)

        for i in range(len(datas)):
            if times:
                self.channelComponents[i]['overrideX'] = True# csvArray.T[times[i]]
                times_forw = np.copy(csvArray.T[times[i]][1:])
                times_bckw = np.copy(csvArray.T[times[i]][:-1])
                self.channelComponents[i]['discr'] = 1/np.mean(times_forw-times_bckw)
            self.channelComponents[i]['data'] = csvArray.T[datas[i]]
            self.updateChannelData(i)

    def loadFilterConfigs(self):
        fileName = pswidg.QFileDialog.getOpenFileName(self, "Завантажити налаштування фільтрів", getcwd(), "Файл JSON (*.json);;Всі файли (*.*)")[0]
        if not fileName: return
        with open(fileName, 'r') as file:
            try:
                superdict = json.load(file)
            except json.decoder.JSONDecodeError:
                pswidg.QMessageBox.critical(self, "Помилка", "Це не валідний файл JSON.")
                return

        resetFC = deepcopy(self.filterComponents) # To reset any breakage

        for i in range(len(self.channelComponents)):
            try:
                filtersdict = superdict[f'channel{i+1}']
                for j in range(len(self.filterComponents[i])):
                    currentFilter = filtersdict[chr(j+65)]
                    assert currentFilter['type'] in Filter.FILTER_ARGS_AND_TYPES.keys()
                    assert currentFilter['approx'] in Filter.CHEBY_ARG_NAMES.keys()
                    self.filterComponents[i][j].type = currentFilter['type']
                    del currentFilter["type"]
                    self.filterComponents[i][j].resetArgdict()
                    assert self.filterComponents[i][j].argdict.keys() == currentFilter.keys()
                    for key in self.filterComponents[i][j].argdict.keys():
                        if key == "approx": continue
                        assert float(currentFilter[key])>=0 # This will cause a ValueError or AssertionError if smth fails
                    self.filterComponents[i][j].argdict = currentFilter
            except (AssertionError, ValueError):
                self.filterComponents = resetFC
                pswidg.QMessageBox.critical(self, "Помилка", "Некоректні значення в параметрах фільтрів.")
            except KeyError:
                self.filterComponents = resetFC
                pswidg.QMessageBox.critical(self, "Помилка", "Файл конфігурації не є відповідним до формату налаштувань фільтрів.\nМоже, це налаштування каналу?")


class FormatEditor(pswidg.QMainWindow):
    def __init__(self, mainwindow: MainWindow) -> None:
        super().__init__()
        self.mainwindow = mainwindow
        self.setWindowTitle('Налаштування формату введення/виведення')
        mainContainer = pswidg.QWidget()
        self.mainGrid = pswidg.QGridLayout(mainContainer)
        self.mainGrid.setAlignment(Qt.AlignmentFlag.AlignTop)
        modeSetLabel = pswidg.QLabel('Режим прийому даних:')
        self.modeCBox = pswidg.QComboBox()
        self.modeCBox.addItems(['Текстовий', 'Двійковий'])
        self.modeCBox.setCurrentIndex(int(self.mainwindow.isBinaryMode))
        self.modeCBox.currentTextChanged.connect(self.updateConfigListings)
        self.modeCBox.setFixedWidth(INPUT_FIELDS_W*1.5)
        self.mainGrid.addWidget(modeSetLabel, 0, 0)
        self.mainGrid.addWidget(self.modeCBox, 0, 1)

        # holds references to config items as pairs (label, value)
        self.configWidgets = []

        self.setCentralWidget(mainContainer)
        self.updateConfigListings()
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)

    def updateConfigListings(self) -> None:
        for pair in self.configWidgets:
            pair[0].deleteLater()
            pair[1].deleteLater()
        self.configWidgets = []

        self.mainwindow.isBinaryMode = self.modeCBox.currentText() == 'Двійковий'
        if not self.mainwindow.isBinaryMode:
            lbl = pswidg.QLabel('Роздільник:')
            separator = pswidg.QLineEdit(self.mainwindow.separator)
            separator.setFixedWidth(INPUT_FIELDS_W)
            self.mainGrid.addWidget(lbl, 1, 0)
            self.mainGrid.addWidget(separator, 1, 1)
            separator.textChanged.connect(self.setTextSeparator)

            encoderLbl = pswidg.QLabel('Кодування: ')
            encoding = pswidg.QLineEdit(self.mainwindow.encoding)
            encoding.setFixedWidth(INPUT_FIELDS_W)
            self.mainGrid.addWidget(encoderLbl, 2, 0)
            self.mainGrid.addWidget(encoding, 2, 1)
            encoding.textChanged.connect(self.setEncoding)

            self.configWidgets = [(lbl, separator), (encoderLbl, encoding)]
        else:
            for i in range(1, 5):
                lbl = pswidg.QLabel(f'Тип даних каналу {i}:')
                typeCBox = pswidg.QComboBox()
                typeCBox.addItems(BINARY_FORMATS.keys())
                typeCBox.chnlIndex = i-1
                typeCBox.setCurrentText(BINARY_FORMATS_INV[self.mainwindow.binFormat[i-1]])
                typeCBox.currentTextChanged.connect(self.setBinFormat)
                self.mainGrid.addWidget(lbl, i, 0)
                self.mainGrid.addWidget(typeCBox, i, 1)
                self.configWidgets.append((lbl, typeCBox))
            endiannessLbl = pswidg.QLabel('Порядок байтів:')
            endiannessCBox = pswidg.QComboBox()
            endiannessCBox.addItems(['Native', 'Big-Endian', 'Little-Endian'])
            endiannessCBox.setCurrentText(self.mainwindow.endianness)
            endiannessCBox.currentTextChanged.connect(self.setEndianness)
            self.configWidgets.append((endiannessLbl, endiannessCBox))
            self.mainGrid.addWidget(endiannessLbl, 5, 0)
            self.mainGrid.addWidget(endiannessCBox, 5, 1)

    def setBinFormat(self) -> None:
        self.mainwindow.binFormat[self.sender().chnlIndex] = BINARY_FORMATS[self.sender().currentText()]

    def setEndianness(self) -> None:
        self.mainwindow.endianness = self.sender().currentText()

    def setTextSeparator(self) -> None:
        self.mainwindow.separator = self.sender().text()

    def setEncoding(self) -> None:
        self.mainwindow.encoding = self.sender().text()

class ConfigWindow(pswidg.QMainWindow):
    def __init__(self, mainwindow: MainWindow, channel: int) -> None:
        # TODO Optimize window creation routines!!
        super().__init__()
        self.mainwindow = mainwindow
        self.channelNum = channel
        self.setWindowTitle(f"Налаштування каналу {channel+1}")

        # subcontrols layout
        subctrl = pswidg.QWidget()
        subctrlGridBox = pswidg.QGridLayout(subctrl)
        titleLabel = pswidg.QLabel(f"Канал №{channel+1}:")
        titleLabel.setFont(importantFont)

        sub_chNameLabel = pswidg.QLabel("Назва каналу:")
        self.sub_chName = pswidg.QLineEdit(
            self.mainwindow.channelComponents[self.channelNum]['chName'].text()
        )
        self.sub_chName.textChanged.connect(self.updateChannel)

        sub_discrLabel = pswidg.QLabel("Частота дискретизації в Герцах:")
        self.sub_discr = pswidg.QLineEdit(
            str( self.mainwindow.channelComponents[self.channelNum]['discr'] ).replace('.', ',')
        )
        self.sub_discr.setValidator(positDoublesOnly)
        self.sub_discr.setFixedWidth(INPUT_FIELDS_W)
        self.sub_discr.textChanged.connect(self.updateChannel)

        sub_unitLabel = pswidg.QLabel("Одиниці вимірювання осі Y:")
        self.sub_unit = pswidg.QLineEdit(
            self.mainwindow.channelComponents[self.channelNum]['unit']
        )
        self.sub_unit.setFixedWidth(INPUT_FIELDS_W)
        self.sub_unit.textChanged.connect(self.updateChannel)

        sub_scaleLabel = pswidg.QLabel("Масштаб осі Y (можна й від'ємний):")
        self.sub_scale = pswidg.QLineEdit(
            str( self.mainwindow.channelComponents[self.channelNum]['scale'] ).replace('.', ',')
        )
        self.sub_scale.setFixedWidth(INPUT_FIELDS_W)
        self.sub_scale.setValidator(doublesOnly)
        self.sub_scale.textChanged.connect(self.updateChannel)

        sub_zeroOffsetLabel = pswidg.QLabel("Зміщення осі Y в заданих одиницях:")
        self.sub_zeroOffset = pswidg.QLineEdit(
            str( self.mainwindow.channelComponents[self.channelNum]['zeroOffset'] ).replace('.', ',')
        )
        self.sub_zeroOffset.setValidator(doublesOnly)
        self.sub_zeroOffset.setFixedWidth(INPUT_FIELDS_W)
        self.sub_zeroOffset.textChanged.connect(self.updateChannel)

        self.sub_timeWindow0Label = pswidg.QLabel("Початок часового вікна (порожній - початок відліку):")
        self.sub_timeWindow0 = pswidg.QLineEdit(
            str( self.mainwindow.channelComponents[self.channelNum]['timeWindow0'] ).replace('.', ',')
        )
        self.sub_timeWindow0.setFixedWidth(INPUT_FIELDS_W)
        self.sub_timeWindow0.setValidator(doublesOnly)
        self.sub_timeWindow0.textChanged.connect(self.updateChannel)

        self.sub_timeWindow1Label = pswidg.QLabel("Кінець часового вікна (порожній - остання точка даних):")
        tw1 = self.mainwindow.channelComponents[self.channelNum]['timeWindow1']
        self.sub_timeWindow1 = pswidg.QLineEdit(
            str(tw1).replace('.', ',') if tw1!=None else ''
        )
        self.sub_timeWindow1.setFixedWidth(INPUT_FIELDS_W)
        self.sub_timeWindow1.setValidator(doublesOnly)
        self.sub_timeWindow1.textChanged.connect(self.updateChannel)

        saveBtn = pswidg.QPushButton("Зберегти налашт.")
        saveBtn.clicked.connect(lambda: self.mainwindow.saveChannelConfig(self.channelNum))
        saveBtn.setFixedWidth(INPUT_FIELDS_W*2)

        loadBtn = pswidg.QPushButton("Завантажити налашт.")
        loadBtn.clicked.connect(self.load)
        loadBtn.setFixedWidth(INPUT_FIELDS_W*2)

        # subcontrols adding
        subctrlGridBox.addWidget(titleLabel,0,0)
        subctrlGridBox.addWidget(sub_chNameLabel,1,0)
        subctrlGridBox.addWidget(self.sub_chName,1,1)
        subctrlGridBox.addWidget(sub_discrLabel,2,0)
        subctrlGridBox.addWidget(self.sub_discr,2,1)
        subctrlGridBox.addWidget(sub_unitLabel,3,0)
        subctrlGridBox.addWidget(self.sub_unit,3,1)
        subctrlGridBox.addWidget(sub_scaleLabel,4,0)
        subctrlGridBox.addWidget(self.sub_scale,4,1)
        subctrlGridBox.addWidget(sub_zeroOffsetLabel,5,0)
        subctrlGridBox.addWidget(self.sub_zeroOffset,5,1)
        subctrlGridBox.addWidget(self.sub_timeWindow0Label,6,0)
        subctrlGridBox.addWidget(self.sub_timeWindow0,6,1)
        subctrlGridBox.addWidget(self.sub_timeWindow1Label,7,0)
        subctrlGridBox.addWidget(self.sub_timeWindow1,7,1)
        subctrlGridBox.addWidget(saveBtn,8,0)
        subctrlGridBox.addWidget(loadBtn,8,1)
        if self.mainwindow.channelComponents[self.channelNum]["overrideX"]: # De-uglified override X warning
            subctrlGridBox.addWidget(pswidg.QLabel("Канал містить власну вісь часу. Частота дискретизації керується нею."), 9, 0)
            self.sub_discr.setDisabled(True)
        self.setCentralWidget(subctrl)
        self.setFixedSize(self.sizeHint())

    def updateChannel(self) -> None:
        discr = self.sub_discr.text() # the if value: set value thing is done to prevent empty fields from raising ValueErrors
        scale = self.sub_scale.text()
        zeroOffset = self.sub_zeroOffset.text()
        unit = self.sub_unit.text()
        chName = self.sub_chName.text()
        tw0 = self.sub_timeWindow0.text()
        tw1 = self.sub_timeWindow1.text()
        if discr: self.mainwindow.channelComponents[self.channelNum]['discr'] = qtfloat(discr)
        if scale: self.mainwindow.channelComponents[self.channelNum]['scale'] = qtfloat(scale)
        if zeroOffset: self.mainwindow.channelComponents[self.channelNum]['zeroOffset'] = qtfloat(zeroOffset)
        if unit: 
            self.mainwindow.channelComponents[self.channelNum]['unit'] = unit
            self.mainwindow.channelComponents[self.channelNum]['graph'].setLabel('left', f"Величина, {unit}")
        if chName: 
            self.mainwindow.channelComponents[self.channelNum]['chName'].setText(chName)
            self.mainwindow.channelComponents[self.channelNum]['line'].getViewBox().register(chName) # FIXME works poorly with renaming channels
        if tw0: self.mainwindow.channelComponents[self.channelNum]['timeWindow0'] = qtfloat(tw0)
        else: self.mainwindow.channelComponents[self.channelNum]['timeWindow0'] = 0
        if tw1: self.mainwindow.channelComponents[self.channelNum]['timeWindow1'] = qtfloat(tw1)
        else: self.mainwindow.channelComponents[self.channelNum]['timeWindow1'] = None
        self.mainwindow.updateChannelData(self.channelNum)

    def load(self):
        self.mainwindow.loadChannelConfig(self.channelNum)
        self.close()

class CSVDataFmtDialog(pswidg.QMainWindow):
    def __init__(self, mainwindow: MainWindow, filename: str, save=False) -> None:
        super().__init__()
        self.mainwindow = mainwindow
        self.filename = filename
        self.setWindowTitle("Формат CSV")
        self.save = save
        maincontainer = pswidg.QWidget()
        maingrid = pswidg.QGridLayout(maincontainer)
        maingrid.setAlignment(Qt.AlignmentFlag.AlignTop)
        maingrid.addWidget(pswidg.QLabel('Роздільник:'), 0, 0)

        self.sepGetter = pswidg.QLineEdit(text=',')
        self.sepGetter.setFixedWidth(INPUT_FIELDS_W)
        maingrid.addWidget(self.sepGetter, 0, 1)

        self.ignoreTime = pswidg.QCheckBox('Використовувати част. дискр. каналу')
        self.ignoreTime.checkStateChanged.connect(self.updateTimeIgnorance)
        maingrid.addWidget(self.ignoreTime, 1, 0)
        self.ignoreTime.setHidden(self.save)

        self.timeCols = []
        self.dataCols = []

        for i in range(len(self.mainwindow.channelComponents)):
            self.timeCols.append(pswidg.QLineEdit(text=str(i+1)))
            maingrid.addWidget(pswidg.QLabel(f'Стовпець часу каналу {i+1}:'), 2*i+2, 0)
            maingrid.addWidget(self.timeCols[i], 2*i+2, 1)
            self.dataCols.append(pswidg.QLineEdit(text=str(i+1+len(self.mainwindow.channelComponents))))
            maingrid.addWidget(pswidg.QLabel(f'Стовпець даних каналу {i+1}:'), 2*i+3, 0)
            maingrid.addWidget(self.dataCols[i], 2*i+3, 1)

            self.timeCols[i].setFixedWidth(INPUT_FIELDS_W)
            self.timeCols[i].setValidator(positiveOnly)
            self.dataCols[i].setFixedWidth(INPUT_FIELDS_W)
            self.dataCols[i].setValidator(positiveOnly)

        cancelBtn = pswidg.QPushButton('Скасувати')
        # cancelBtn.setFixedWidth(INPUT_FIELDS_W)
        cancelBtn.clicked.connect(self.close)
        maingrid.addWidget(cancelBtn, 2*i+4, 0)

        confirmBtn = pswidg.QPushButton('Підтвердити')
        # confirmBtn.setFixedWidth(INPUT_FIELDS_W)
        confirmBtn.clicked.connect(self.finalizeLoading)
        maingrid.addWidget(confirmBtn, 2*i+4, 1)

        self.setCentralWidget(maincontainer)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)

    def finalizeLoading(self):
        time_col_nums = []
        data_col_nums = []
        if not self.ignoreTime.isChecked():
            for tcol in self.timeCols:
                time_col_nums.append(int(tcol.text())-1)
        for dcol in self.dataCols:
            data_col_nums.append(int(dcol.text())-1)
        if self.save:
            self.mainwindow.finalizeSavingData(name=self.filename, sep=self.sepGetter.text(), times_pos=time_col_nums, datas_pos=data_col_nums)
        else:
            self.mainwindow.finalizeLoadingData(name=self.filename, sep=self.sepGetter.text(), times=time_col_nums, datas=data_col_nums)
        self.close()

    def updateTimeIgnorance(self):
        for timecol in self.timeCols:
            timecol.setDisabled(self.ignoreTime.isChecked())

class TextInputDialog(pswidg.QMainWindow):
    """A dialog window that asks the user to input a given piece of text and saves it to an attribute of the main window.
    You may optionally attach a validator for numeric types and a function to be called after the user hits OK.  
    ### Arguments:  
    mainwindow: The main window instance.  
    attrname: The name of the MainWindow attribute which will be modified thru __setattr__.  
    title: The window name.  
    desc: The description of the prompt.  
    numtype: The type of number to set filtering. "n" is a natural num, "+" is a positive double, "." is any double.  
    default: The default value of the prompt.  
    after: The function to be called after the user hits OK. Must take no mandatory arguments."""
    def __init__(self, mainwindow: MainWindow, attrname: str, title: str, desc: str,\
                  numtype: str=None, default: str=None, after=None) -> None:
        super().__init__()
        self.mainwindow = mainwindow
        self.attrname = attrname
        self.numtype = numtype
        self.after = after
        self.setWindowTitle(title)
        mainContainer = pswidg.QWidget()
        mainLayout = pswidg.QVBoxLayout(mainContainer)
        mainLayout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        helpText = pswidg.QLabel(desc)
        self.sepInput = pswidg.QLineEdit(default if default else '')
        if numtype == 'n': # Positive ints only
            self.sepInput.setValidator(positiveOnly)
        elif numtype == '+': # Positive doubles only
            self.sepInput.setValidator(positDoublesOnly)
        elif numtype == '.': # Doubles only
            self.sepInput.setValidator(doublesOnly)
        okBtn = pswidg.QPushButton('Підтвердити')
        okBtn.clicked.connect(self.finalize)
        mainLayout.addWidget(helpText)
        mainLayout.addWidget(self.sepInput)
        mainLayout.addWidget(okBtn)
        self.setCentralWidget(mainContainer)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)

    def finalize(self) -> None:
        final = self.sepInput.text()
        if self.numtype == 'n':
            final = int(final)
        elif self.numtype != None:
            final = float(final)
        self.mainwindow.__setattr__(self.attrname, final)
        self.close()
        if self.after:
            self.after()
        
main = pswidg.QApplication()

win = MainWindow()
win.show()

main.exec()