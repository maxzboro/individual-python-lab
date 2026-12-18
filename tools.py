import PySide6.QtWidgets as pswidg
from PySide6.QtGui import Qt, QFont
from PySide6.QtCore import QTimer, QRunnable, Slot
from globals import *
print("Bear with us, importing scipy.signal...")
import scipy.signal
import numpy as np
print("Done importing.")
import serial
import struct
from math import sin, cos
from time import sleep

boldFont = QFont()
boldFont.setBold(True)

class CursorTool(pswidg.QMainWindow):
    def __init__(self, mainwindow: pswidg.QMainWindow) -> None:
        super().__init__()
        self.doSync = False
        self.mainwindow = mainwindow
        self.setWindowTitle('Інструмент "Курсори"')

        self.updateTimer = QTimer(self)
        self.updateTimer.setInterval(10)
        self.updateTimer.timeout.connect(self.updateChannelAttachments)
        self.updateTimer.start()

        container = pswidg.QWidget()
        self.componentGrid = pswidg.QGridLayout(container)
        self.componentGrid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.syncCheckBox = pswidg.QCheckBox('Синхрон.')
        self.componentGrid.addWidget(self.syncCheckBox,0,0)

        col = 0
        for heading in ['Назва каналу', '🔻Поз. 1', '◽Поз. 2', 'Комп. 1', 'Комп. 2', 'Знач.']:
            label = pswidg.QLabel(heading)
            label.setFont(boldFont)
            self.componentGrid.addWidget(label, 1, col)
            col+=1

        # stores lists of the following structure:
        # the cursor view widgets list for later deletion in the order [nameWidget, pos1, pos2, values] 
        # and additionally a tuple with the cursor times and values as the 5th elem
        # in the format [pos1, val1, pos2, val2]
        self.cursorComponents = []

        self.compare1 = pswidg.QComboBox()
        self.compare1.setFixedWidth(INPUT_FIELDS_W*0.8)
        self.compare2 = pswidg.QComboBox()
        self.compare2.setFixedWidth(INPUT_FIELDS_W*0.8)
        comparisonValues = ['']
        for i in range(1,5):
            comparisonValues.append(f'{i}.1')
            comparisonValues.append(f'{i}.2')
        self.compare1.addItems(comparisonValues)
        self.compare2.addItems(comparisonValues)

        self.compareOut = pswidg.QLabel('')

        self.componentGrid.addWidget(pswidg.QLabel('Порівняти:'), 6, 0)
        self.componentGrid.addWidget(self.compare1, 6, 1)
        self.componentGrid.addWidget(self.compare2, 6, 2)
        self.componentGrid.addWidget(self.compareOut, 6, 5)
        self.setCentralWidget(container)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)

    def updateChannelAttachments(self) -> None:
        required = len(self.mainwindow.channelComponents)
        current = len(self.cursorComponents)

        if(current > required):
            for i in range(required, current):
                for widget in self.cursorComponents[i][:-1]:
                    widget.deleteLater()
            for i in range(required, current):
                del self.cursorComponents[required]
        elif(required > current):
            for i in range(current, required):
                name = pswidg.QLabel(self.mainwindow.channelComponents[i]['chName'].text())
                pos1 = pswidg.QLineEdit()
                pos1.setFixedWidth(INPUT_FIELDS_W*0.8)
                pos1.setValidator(doublesOnly)
                pos2 = pswidg.QLineEdit()
                pos2.setFixedWidth(INPUT_FIELDS_W*0.8)
                pos2.setValidator(doublesOnly)
                values = pswidg.QLabel("---")

                flt1 = pswidg.QLineEdit()
                flt1.setFixedWidth(INPUT_FIELDS_W*0.6)
                flt1.setValidator(doublesOnly)
                flt2 = pswidg.QLineEdit()
                flt2.setFixedWidth(INPUT_FIELDS_W*0.6)
                flt2.setValidator(doublesOnly)

                widgets = [name, pos1, pos2, flt1, flt2, values, (None, None, None, None)]
                col = 0
                for widget in widgets[:-1]:
                    self.componentGrid.addWidget(widget, i+2, col)
                    col+=1

                self.cursorComponents.append(widgets)

        for i in range(len(self.cursorComponents)):
            component = self.cursorComponents[i]
            if i>0:
                component[1].setReadOnly(self.syncCheckBox.isChecked())
                component[2].setReadOnly(self.syncCheckBox.isChecked())
                if(self.syncCheckBox.isChecked()):
                    component[1].setText(self.cursorComponents[0][1].text())
                    component[2].setText(self.cursorComponents[0][2].text())

            source1 = self.mainwindow.channelComponents[i]['data']
            source2 = self.mainwindow.channelComponents[i]['data']
            if compos1 := component[3].text():
                if int(compos1) < len(self.mainwindow.filterPlots[i]):
                    source1 = self.mainwindow.filterPlots[i][int(compos1)].getData()[1]

            if compos2 := component[4].text():
                if int(compos2) < len(self.mainwindow.filterPlots[i]):
                    source2 = self.mainwindow.filterPlots[i][int(compos2)].getData()[1]
            
            if len(source1)*len(source2) == 0: continue

            maxtime = (len(source1)-1)/self.mainwindow.channelComponents[i]['discr'] # it does not matter what source is used, they are all of the same len
            component[0].setText(self.mainwindow.channelComponents[i]['chName'].text())

            try:
                pos1 = component[1].text().replace(',', '.'); pos1 = process_time_window(float(pos1), maxtime) if pos1 else None
                pos2 = component[2].text().replace(',', '.'); pos2 = process_time_window(float(pos2), maxtime) if pos2 else None
            except ValueError:
                pos1 = None
                pos2 = None

            self.mainwindow.channelComponents[i]['cursors'] = (pos1, pos2)
            val1 = None
            val2 = None
            output = '---'

            if not pos1 is None:
                val1 = source1[int(pos1*self.mainwindow.channelComponents[i]['discr'])]
            if not pos2 is None:
                val2 = source2[int(pos2*self.mainwindow.channelComponents[i]['discr'])]

            if pos1 == None and pos2 != None:
                output = f'{round(val2, 3)} {self.mainwindow.channelComponents[i]['unit']}'
                self.mainwindow.channelComponents[i]['cur1'].setData([],[])
                self.mainwindow.channelComponents[i]['cur2'].setData([pos2],[val2])
            elif pos1 != None and pos2 == None:
                output = f'{round(val1, 3)} {self.mainwindow.channelComponents[i]['unit']}'
                self.mainwindow.channelComponents[i]['cur1'].setData([pos1],[val1])
                self.mainwindow.channelComponents[i]['cur2'].setData([],[])
            elif pos1 != None and pos2 != None:
                output = f'{round(val1, 3)}, {round(val2, 3)} {self.mainwindow.channelComponents[i]['unit']}'
                self.mainwindow.channelComponents[i]['cur1'].setData([pos1],[val1])
                self.mainwindow.channelComponents[i]['cur2'].setData([pos2],[val2])
            else:
                self.mainwindow.channelComponents[i]['cur1'].setData([],[])
                self.mainwindow.channelComponents[i]['cur2'].setData([],[])

            component[5].setText(output)
            component[6] = (pos1, val1, pos2, val2)
        if(self.compare1.currentText() and self.compare2.currentText()):
            ch1 = int(self.compare1.currentText()[0])-1, int(self.compare1.currentText()[2])-1
            ch2 = int(self.compare2.currentText()[0])-1, int(self.compare2.currentText()[2])-1
            lenComponents = len(self.cursorComponents)
            if(ch1[0]>=lenComponents or ch2[0]>=lenComponents):
                self.compareOut.setText('⚠️ Не існує каналу.')
            else:
                comp1 = self.cursorComponents[ch1[0]]
                comp2 = self.cursorComponents[ch2[0]]
                pos1 = comp1[6][2*ch1[1]]
                val1 = comp1[6][1+2*ch1[1]]
                pos2 = comp2[6][2*ch2[1]]
                val2 = comp2[6][1+2*ch2[1]]

                if(pos1 is None or pos2 is None):
                    self.compareOut.setText('⚠️ Не існує курсора.')
                else:
                    self.compareOut.setText(f'∆t={round(pos2-pos1,3)} с; ∆y={round(val2-val1,3)}')


    def closeEvent(self, event):
        self.updateTimer.stop()
        for component in self.mainwindow.channelComponents:
            component['cur1'].setData([],[])
            component['cur2'].setData([],[])
        return super().closeEvent(event)

class Filter:
    FILTER_ARGS_AND_TYPES = {
        "Low-Pass": {
            'Апроксимація_approx': 'Баттерворта',
            'Порядок_N': '1',
            'Частота зрізу (Гц)_fC': '1',
            'Пульсація/зріз (дБ)_cheby': '1'
        },
        "High-Pass": {
            'Апроксимація_approx': 'Баттерворта',
            'Порядок_N': '1',
            'Частота зрізу (Гц)_fC': '1',
            'Пульсація/зріз (дБ)_cheby': '1'
        },
        "Смуговий": {
            'Апроксимація_approx': 'Баттерворта',
            'Порядок_N': '1',
            'Нижня частота (Гц)_fL': '1',
            'Верхня частота (Гц)_fH': '1',
            'Пульсація/зріз (дБ)_cheby': '1'
        },
        "Режекторний": {
            'Апроксимація_approx': 'Баттерворта',
            'Порядок_N': '1',
            'Нижня частота (Гц)_fL': '1',
            'Верхня частота (Гц)_fH': '1',
            'Пульсація/зріз (дБ)_cheby': '1'
        },
        "Вимкнено": {}
    }

    CHEBY_ARG_NAMES = {
        "Баттерворта": "",
        "Чебишева І": "Пульсація (дБ):",
        "Чебишева ІІ": "Зріз (дБ):"
    }

    def __init__(self, type='Вимкнено'):
        self.type = type
        self.argdict = {}
        self.lastError = ''
    
    def argdictFmt(self) -> list[str]:
        """Returns a list with argument names for each filter type."""
        return self.FILTER_ARGS_AND_TYPES[self.type].keys()

    def resetArgdict(self) -> None:
        """Resets the filter's argdict to (usually a new) default."""
        new_argdict = {}
        for argname in self.FILTER_ARGS_AND_TYPES[self.type]:
            key = argname.split('_')[1]
            new_argdict[key] = self.FILTER_ARGS_AND_TYPES[self.type][argname]
        self.argdict = new_argdict

    def __repr__(self):
        return f"<Filter type {self.type}, argdict {self.argdict}>"

    def applyFilter(self, dataIn: np.ndarray, sampling_f: float) -> np.ndarray:
        TYPE_LOCALE = {
            "Low-Pass": 'lowpass',
            "High-Pass": 'highpass',
            "Смуговий": 'bandpass',
            "Режекторний": 'bandstop'
        }

        try:
            freqParam = qtfloat(self.argdict.get('fC', '-1'))
            if freqParam == -1:
                freqParam = [qtfloat(self.argdict['fL']), qtfloat(self.argdict['fH'])]

            match self.argdict['approx']: # Stub functionality for testing the Composer
                case "Баттерворта":
                    b, a = scipy.signal.butter(qtint(self.argdict['N']), freqParam, TYPE_LOCALE[self.type], fs=sampling_f)
                case "Чебишева І":
                    b, a = scipy.signal.cheby1(qtint(self.argdict['N']), qtfloat(self.argdict['cheby']), freqParam, TYPE_LOCALE[self.type], fs=sampling_f)
                case "Чебишева ІІ":
                    b, a = scipy.signal.cheby2(qtint(self.argdict['N']), qtfloat(self.argdict['cheby']), freqParam, TYPE_LOCALE[self.type], fs=sampling_f)

            self.lastError = ''
            return scipy.signal.lfilter(b, a, dataIn)

        except ValueError as err:
            self.lastError = str(err)
            return np.empty(0)

        except KeyError:
            return dataIn

class FilterTool(pswidg.QMainWindow):
    def __init__(self, mainwindow: pswidg.QMainWindow) -> None:
        super().__init__()
        self.mainwindow = mainwindow
        self.setWindowTitle('Інструмент "Фільтри"')
        self.channelConfigurers: list[pswidg.QHBoxLayout] = []

        primaryContainer = pswidg.QWidget()

        primaryVLayout = pswidg.QVBoxLayout(primaryContainer)
        primaryVLayout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Channel selector
        chnlSelectorLayout = pswidg.QHBoxLayout()
        chnlSelectorLayout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        chnlSelectorLayout.addWidget(pswidg.QLabel("Вибір каналу для редагування: "))
        self.chnlSelectorCBox = pswidg.QComboBox()
        self.chnlSelectorCBox.addItems(['1', '2', '3', '4'])
        self.chnlSelectorCBox.setFixedWidth(INPUT_FIELDS_W)
        self.chnlSelectorCBox.currentIndexChanged.connect(self.changeChannel)
        chnlSelectorLayout.addWidget(self.chnlSelectorCBox)

        # Channel selector integration
        primaryVLayout.addLayout(chnlSelectorLayout)
        self.typeCBoxes: list[pswidg.QComboBox] = [None, None, None]
        for i in range(3):
            primaryVLayout.addWidget(pswidg.QLabel("Фільтр "+"ABC"[i], font=importantFont))
            chnlConfigurer = pswidg.QHBoxLayout()
            chnlConfigurer.setAlignment(Qt.AlignmentFlag.AlignLeft)
            chnlConfigurer.addWidget(pswidg.QLabel("Тип: "))
            self.typeCBoxes[i] = pswidg.QComboBox()
            self.typeCBoxes[i].filterIndex = i
            self.typeCBoxes[i].whoami = 'type'
            self.typeCBoxes[i].setFixedWidth(INPUT_FIELDS_W*1.5)
            self.typeCBoxes[i].addItems(Filter.FILTER_ARGS_AND_TYPES.keys())
            self.typeCBoxes[i].textActivated.connect(self.updateFilter)
            chnlConfigurer.addWidget(self.typeCBoxes[i])
            primaryVLayout.addLayout(chnlConfigurer)
            self.channelConfigurers.append(chnlConfigurer)

        # Making the Filter Composer
        primaryVLayout.addWidget(pswidg.QLabel('Композитор фільтрів', font=importantFont))
        self.composerBox = pswidg.QTextEdit()
        primaryVLayout.addWidget(self.composerBox)
        self.errorBar = pswidg.QLabel('✅ Все добре.')
        primaryVLayout.addWidget(self.errorBar)

        # Error flags
        self.errorFlags = {
            "composer": [False, 'Недійсні символи в Композиторі.'],
            "filter0": [False, 'Недійсні параметри фільтра A.'],
            "filter1": [False, 'Недійсні параметри фільтра B.'],
            "filter2": [False, 'Недійсні параметри фільтра C.'],
        }

        self.changeChannel()
        self.setCentralWidget(primaryContainer)
        self.composerBox.textChanged.connect(self.updateComposer)

        self.autoErrorCheck = QTimer(self)
        self.autoErrorCheck.setInterval(500)
        self.autoErrorCheck.timeout.connect(self.getFilterErrors)
        self.autoErrorCheck.start()

        self.chebyLabels = []
        self.chebyEntries = []

    def getFilterErrors(self) -> None:
        i = 0
        for filt in self.mainwindow.filterComponents[self.chnlSelectorCBox.currentIndex()]:
            lastError = filt.lastError
            self.errorFlags[f'filter{i}'] = [bool(lastError), f'Фільтр {"ABC"[i]}: '+lastError]
            i+=1
        for couple in self.errorFlags.values():
            if couple[0]: 
                self.errorBar.setText('🛑 '+couple[1])
                break
        else:
            self.errorBar.setText('✅ Все добре.')
        # print(self.errorFlags)

    def setErrorFlag(self, fname: str, istrue: bool) -> None:
        self.errorFlags[fname][0] = istrue

    def updateComposer(self) -> None:
        comptext = self.composerBox.toPlainText()
        for x in comptext:
            if not x.upper() in "ABC\n":
                self.setErrorFlag("composer", True)
                return
        self.setErrorFlag("composer", False)
        self.mainwindow.filterCompositions[self.chnlSelectorCBox.currentIndex()] = comptext
        self.mainwindow.updateChannelData(self.chnlSelectorCBox.currentIndex())

    def changeChannel(self) -> None:
        chnlIndex = self.chnlSelectorCBox.currentIndex()
        # Filters A, B, C updating
        self.chebyLabels = []
        self.chebyEntries = []
        for i in range(3):
            curFilter: Filter = self.mainwindow.filterComponents[chnlIndex][i]

            while(item := self.channelConfigurers[i].itemAt(2)):
                item.wid.deleteLater()
                self.channelConfigurers[i].removeItem(item)

            for argument in curFilter.argdictFmt():
                argspec = argument.split('_')
                lbl = pswidg.QLabel(argspec[0]+':')
                self.channelConfigurers[i].addWidget(lbl)
                if argspec[1] == 'approx':
                    element = pswidg.QComboBox()
                    element.addItems(['Баттерворта', 'Чебишева І', 'Чебишева ІІ'])
                    element.setCurrentText(curFilter.argdict["approx"])
                    element.currentTextChanged.connect(self.updateFilter)
                    element.isLineEdit = False
                    element.setFixedWidth(INPUT_FIELDS_W*1.5)
                else:
                    element = pswidg.QLineEdit()
                    element.setValidator(positDoublesOnly) # it is HIGHLY unlikely that negative parameters will be needed
                    element.setText(str(curFilter.argdict[argspec[1]]))
                    element.textChanged.connect(self.updateFilter)
                    element.isLineEdit = True
                    element.setFixedWidth(INPUT_FIELDS_W)

                if argspec[1] == 'cheby':
                    self.chebyLabels.append(lbl)
                    self.chebyEntries.append(element)
                    lbl.setHidden(curFilter.argdict["approx"] == "Баттерворта")
                    element.setHidden(curFilter.argdict["approx"] == "Баттерворта")
                    lbl.setText(Filter.CHEBY_ARG_NAMES[curFilter.argdict["approx"]])
                    lbl.filterIndex = i

                element.whoami = argspec[1]
                element.filterIndex = i
                self.channelConfigurers[i].addWidget(element)

            self.typeCBoxes[i].setCurrentText(curFilter.type)

        self.composerBox.setText(self.mainwindow.filterCompositions[chnlIndex])
        print(self.mainwindow.filterComponents[chnlIndex])
            
    def updateFilter(self) -> None:
        sender = self.sender()
        if(sender.whoami == 'type'):
            self.mainwindow.filterComponents[self.chnlSelectorCBox.currentIndex()][sender.filterIndex].type = sender.currentText()
            self.mainwindow.filterComponents[self.chnlSelectorCBox.currentIndex()][sender.filterIndex].resetArgdict()
            self.changeChannel()
        else:
            text = sender.text() if sender.isLineEdit else sender.currentText()
            self.mainwindow.filterComponents[self.chnlSelectorCBox.currentIndex()][sender.filterIndex].argdict[sender.whoami] = text
            if sender.whoami == 'approx':
                for x in self.chebyLabels:
                    if x.filterIndex == sender.filterIndex: 
                        x.setHidden(text == "Баттерворта")
                        x.setText(Filter.CHEBY_ARG_NAMES[text])
                for x in self.chebyEntries:
                    if x.filterIndex == sender.filterIndex: 
                        x.setHidden(text == "Баттерворта")
        print(self.mainwindow.filterComponents[self.chnlSelectorCBox.currentIndex()])

class UARTWorker(QRunnable):
    def __init__(self, mainwindow) -> None:
        super().__init__()
        self.mainwindow = mainwindow

    @Slot()
    def run(self) -> None:
        isRunning = True
        TestCounter = 1
        isTesting = False
        while isRunning:
            try:
                if not self.mainwindow.commandQueue.empty():
                    command = self.mainwindow.commandQueue.get_nowait()
                    self.mainwindow.serial.close()
                    print(f'> {command}')
                    match command:
                        case '$CLOSE': isTesting = False
                        case '$QUIT': isRunning = False
                        case other:
                            params = other.split()
                            isTesting = params[0] == TESTING_LITERAL
                            if(not isTesting):
                                if(len(params) == 5):
                                    self.mainwindow.serial = serial.Serial(
                                        port=params[0],
                                        baudrate=int(params[1]),
                                        bytesize=int(params[2]),
                                        parity=params[3],
                                        stopbits=float(params[4]),
                                        timeout=5
                                    )

                if(self.mainwindow.serial.is_open):
                    databytes = self.mainwindow.serial.readline()
                    self.mainwindow.dataQueue.put_nowait(databytes)
                else:
                    if isTesting:
                        if self.mainwindow.isBinaryMode:
                            fmt = ENDIAN_DICT[self.mainwindow.endianness]
                            n = len(self.mainwindow.channelComponents)
                            for x in self.mainwindow.binFormat[:n]:
                                fmt+=x
                            testData = [cos(TestCounter*0.05), sin(TestCounter*0.1)+cos(TestCounter*0.05), cos(TestCounter*0.05)+cos(TestCounter*0.1), sin(TestCounter*0.05)]
                            self.mainwindow.dataQueue.put_nowait(struct.pack(fmt, *testData[:n]))
                        else:
                            self.mainwindow.dataQueue.put_nowait(bytes(f'{cos(TestCounter*0.05)} {sin(TestCounter*0.1)+cos(TestCounter*0.05)} {cos(TestCounter*0.05)+cos(TestCounter*0.1)} {sin(TestCounter*0.05)}', encoding='ascii'))
                        TestCounter+=1
                    sleep(0.1) # to prevent GUI performance sagging by the thread
            except serial.SerialException as exc:
                self.mainwindow.serial.close()
                self.mainwindow.status.showMessage(f'⚠️ Помилка послідовного порту! {repr(exc)}')