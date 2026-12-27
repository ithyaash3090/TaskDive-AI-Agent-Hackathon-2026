// Windows GUI host for the project's virtual environment.
using System;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("TaskDive")]
[assembly: AssemblyProduct("TaskDive")]
[assembly: AssemblyDescription("TaskDive")]

internal static class TaskDive {
    [DllImport(@"__PYTHON_DLL__", CallingConvention = CallingConvention.Cdecl,
        CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int Py_Main(int argc,
        [MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.LPWStr)] string[] argv);

    [STAThread]
    private static int Main() {
        string[] args = Environment.GetCommandLineArgs();
        args[0] = Assembly.GetExecutingAssembly().Location;
        return Py_Main(args.Length, args);
    }
}
