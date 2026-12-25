package com.github.hbldh.bleak;

import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.util.Log;

import org.jnius.PythonJavaClass;
import org.jnius.java_method;

public class PythonBluetoothGattCallback extends PythonJavaClass {
    private static final String TAG = "PythonGattCallback";

    __javainterfaces__ = new String[]{
        "android/bluetooth/BluetoothGattCallback"
    };

    private Object python_callback;

    public PythonBluetoothGattCallback(Object callback) {
        python_callback = callback;
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;II)V")
    public void onConnectionStateChange(BluetoothGatt gatt, int status, int newState) {
        if (python_callback != null) {
            try {
                python_callback.on_connection_state_change(gatt, status, newState);
            } catch (Exception e) {
                Log.e(TAG, "Error in onConnectionStateChange", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;I)V")
    public void onServicesDiscovered(BluetoothGatt gatt, int status) {
        if (python_callback != null) {
            try {
                python_callback.on_services_discovered(gatt, status);
            } catch (Exception e) {
                Log.e(TAG, "Error in onServicesDiscovered", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;Landroid/bluetooth/BluetoothGattCharacteristic;I)V")
    public void onCharacteristicRead(BluetoothGatt gatt, BluetoothGattCharacteristic characteristic, int status) {
        if (python_callback != null) {
            try {
                python_callback.on_characteristic_read(gatt, characteristic, status);
            } catch (Exception e) {
                Log.e(TAG, "Error in onCharacteristicRead", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;Landroid/bluetooth/BluetoothGattCharacteristic;I)V")
    public void onCharacteristicWrite(BluetoothGatt gatt, BluetoothGattCharacteristic characteristic, int status) {
        if (python_callback != null) {
            try {
                python_callback.on_characteristic_write(gatt, characteristic, status);
            } catch (Exception e) {
                Log.e(TAG, "Error in onCharacteristicWrite", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;Landroid/bluetooth/BluetoothGattCharacteristic;)V")
    public void onCharacteristicChanged(BluetoothGatt gatt, BluetoothGattCharacteristic characteristic) {
        if (python_callback != null) {
            try {
                python_callback.on_characteristic_changed(gatt, characteristic);
            } catch (Exception e) {
                Log.e(TAG, "Error in onCharacteristicChanged", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;Landroid/bluetooth/BluetoothGattDescriptor;I)V")
    public void onDescriptorRead(BluetoothGatt gatt, BluetoothGattDescriptor descriptor, int status) {
        if (python_callback != null) {
            try {
                python_callback.on_descriptor_read(gatt, descriptor, status);
            } catch (Exception e) {
                Log.e(TAG, "Error in onDescriptorRead", e);
            }
        }
    }

    @java_method("(Landroid/bluetooth/BluetoothGatt;Landroid/bluetooth/BluetoothGattDescriptor;I)V")
    public void onDescriptorWrite(BluetoothGatt gatt, BluetoothGattDescriptor descriptor, int status) {
        if (python_callback != null) {
            try {
                python_callback.on_descriptor_write(gatt, descriptor, status);
            } catch (Exception e) {
                Log.e(TAG, "Error in onDescriptorWrite", e);
            }
        }
    }
}
