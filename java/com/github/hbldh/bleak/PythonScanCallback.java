package com.github.hbldh.bleak;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.util.Log;

import java.util.List;

import org.jnius.PythonJavaClass;
import org.jnius.java_method;

public class PythonScanCallback extends PythonJavaClass {
    private static final String TAG = "PythonScanCallback";

    __javainterfaces__ = new String[]{
        "android/bluetooth/le/ScanCallback"
    };

    private Object python_callback;

    public PythonScanCallback(Object callback) {
        python_callback = callback;
    }

    @java_method("(I)V")
    public void onScanFailed(int errorCode) {
        Log.d(TAG, "onScanFailed: " + errorCode);
    }

    @java_method("(Landroid/bluetooth/le/ScanResult;)V")
    public void onScanResult(int callbackType, ScanResult result) {
        if (python_callback != null) {
            try {
                python_callback.on_scan_result(callbackType, result);
            } catch (Exception e) {
                Log.e(TAG, "Error in onScanResult", e);
            }
        }
    }

    @java_method("(Ljava/util/List;)V")
    public void onBatchScanResults(List<ScanResult> results) {
        if (python_callback != null) {
            try {
                python_callback.on_batch_scan_results(results);
            } catch (Exception e) {
                Log.e(TAG, "Error in onBatchScanResults", e);
            }
        }
    }
}
