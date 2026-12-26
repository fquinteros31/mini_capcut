Unicode True
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

Name "Mi Video Studio"
OutFile "${OUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\MiVideoStudio"
InstallDirRegKey HKCU "Software\MiVideoStudio" "InstallDir"
RequestExecutionLevel user
SetCompressor zlib

!define MUI_FINISHPAGE_RUN "$INSTDIR\MiVideoStudio.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Abrir Mi Video Studio"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Spanish"

Var TestMode

Function .onInit
    SetShellVarContext current
    ${IfNot} ${RunningX64}
        MessageBox MB_ICONSTOP "Esta compilación requiere Windows de 64 bits."
        Abort
    ${EndIf}
    StrCpy $TestMode "0"
    ${GetParameters} $0
    ClearErrors
    ${GetOptions} $0 "/MVS_TEST" $1
    ${IfNot} ${Errors}
        StrCpy $TestMode "1"
    ${EndIf}
FunctionEnd

Function .onVerifyInstDir
    ${If} ${FileExists} "$INSTDIR\mvs-installed.flag"
        Return
    ${EndIf}
    ClearErrors
    FindFirst $0 $1 "$INSTDIR\*"
    IfErrors checked
  read_entry:
    StrCmp $1 "." next_entry
    StrCmp $1 ".." next_entry
    FindClose $0
    Abort
  next_entry:
    ClearErrors
    FindNext $0 $1
    IfErrors close_handle read_entry
  close_handle:
    FindClose $0
  checked:
FunctionEnd

Section "Editor y motor local de IA" Core
    SectionIn RO
    Call .onVerifyInstDir
    SetOutPath "$INSTDIR"
    File /r "${INPUT_DIR}\*"
    WriteUninstaller "$INSTDIR\Desinstalar.exe"
    FileOpen $0 "$INSTDIR\mvs-installed.flag" w
    FileWrite $0 "Mi Video Studio"
    FileClose $0
    ${If} $TestMode == "0"
        WriteRegStr HKCU "Software\MiVideoStudio" "InstallDir" "$INSTDIR"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\MiVideoStudio" "DisplayName" "Mi Video Studio"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\MiVideoStudio" "DisplayVersion" "${APP_VERSION}"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\MiVideoStudio" "UninstallString" '$\"$INSTDIR\Desinstalar.exe$\"'
        CreateDirectory "$SMPROGRAMS\Mi Video Studio"
        CreateShortcut "$SMPROGRAMS\Mi Video Studio\Mi Video Studio.lnk" "$INSTDIR\MiVideoStudio.exe"
    ${EndIf}
SectionEnd

Section /o "Acceso directo en el escritorio"
    ${If} $TestMode == "0"
        CreateShortcut "$DESKTOP\Mi Video Studio.lnk" "$INSTDIR\MiVideoStudio.exe"
    ${EndIf}
SectionEnd

Function un.onInit
    SetShellVarContext current
    ${IfNot} ${FileExists} "$INSTDIR\mvs-installed.flag"
        Abort
    ${EndIf}
    StrCpy $TestMode "0"
    ${un.GetParameters} $0
    ClearErrors
    ${un.GetOptions} $0 "/MVS_TEST" $1
    ${IfNot} ${Errors}
        StrCpy $TestMode "1"
    ${EndIf}
FunctionEnd

Section "Uninstall"
    SetOutPath "$TEMP"
    Delete "$INSTDIR\MiVideoStudio.exe"
    Delete "$INSTDIR\version.txt"
    Delete "$INSTDIR\LICENSES.md"
    Delete "$INSTDIR\CHANGELOG.md"
    Delete "$INSTDIR\distribucion-windows.md"
    Delete "$INSTDIR\asistente-local.md"
    Delete "$INSTDIR\traslado-actualizacion.md"
    RMDir /r "$INSTDIR\_internal"
    RMDir /r "$INSTDIR\components\ai-runtime"
    RMDir "$INSTDIR\components"
    RMDir /r "$INSTDIR\avisos"
    Delete "$INSTDIR\mvs-installed.flag"
    Delete "$INSTDIR\Desinstalar.exe"
    RMDir "$INSTDIR"
    ${If} $TestMode == "0"
        Delete "$DESKTOP\Mi Video Studio.lnk"
        Delete "$SMPROGRAMS\Mi Video Studio\Mi Video Studio.lnk"
        RMDir "$SMPROGRAMS\Mi Video Studio"
        DeleteRegKey HKCU "Software\MiVideoStudio"
        DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\MiVideoStudio"
    ${EndIf}
SectionEnd
