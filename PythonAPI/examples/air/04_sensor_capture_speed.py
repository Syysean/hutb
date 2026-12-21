#!/usr/bin/env python3
"""CarlaAir Quick Start - Step 4（模型辅助改写版）

在官方 04_sensor_capture.py 基础上改写（模块六 步骤 28）：
  1) 保留 RGB 相机（1280x720、fov 100），改由命令行参数控制采集帧数与间隔，直接用 save_to_disk 存图；
  2) 新增两类传感器：sensor.lidar.ray_cast（32 线 LiDAR）与 sensor.other.gnss（GNSS）；
  3) 新增车速控制：autopilot + TrafficManager.vehicle_percentage_speed_difference(vehicle, -speed_pct)，
     speed_pct=30 表示比道路限速快 30%（0 表示不调整，做对照组）；
  4) 新增统计：逐帧记录车速（km/h）、LiDAR 点数、GNSS 位置，结束时打印均值并写 summary JSON。

用法：
  python 04_sensor_capture_speed.py --speed-pct 30 --frames 8 --out ./m6_step28
"""
import argparse
import json
import queue
import time

import carla
import numpy as np


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='localhost')
    p.add_argument('-p', '--port', default=2000, type=int)
    p.add_argument('--speed-pct', default=30, type=int,
                   help='比限速快的百分比（传给 vehicle_percentage_speed_difference 的值取负）；0 为不调整')
    p.add_argument('--frames', default=8, type=int)
    p.add_argument('--interval', default=0.5, type=float)
    p.add_argument('--out', default='./m6_step28', help='输出文件前缀')
    return p.parse_args()


def main():
    args = parse_args()
    client = carla.Client(args.host, args.port)
    client.set_timeout(30)
    world = client.get_world()
    bp_lib = world.get_blueprint_library()

    # 生成带传感器的车辆（与官方脚本同一选点规则：x > 55 的第一个出生点）
    spawn_points = world.get_map().get_spawn_points()
    target = [sp for sp in spawn_points if sp.location.x > 55][0]
    vehicle = world.spawn_actor(bp_lib.find('vehicle.tesla.model3'), target)

    # 车速调整：autopilot + TrafficManager 限速差
    tm = client.get_trafficmanager()
    vehicle.set_autopilot(True, tm.get_port())
    if args.speed_pct:
        tm.vehicle_percentage_speed_difference(vehicle, -abs(args.speed_pct))

    # 传感器 1：RGB 相机（同官方）
    cam_bp = bp_lib.find('sensor.camera.rgb')
    cam_bp.set_attribute('image_size_x', '1280')
    cam_bp.set_attribute('image_size_y', '720')
    cam_bp.set_attribute('fov', '100')
    camera = world.spawn_actor(cam_bp, carla.Transform(carla.Location(x=1.5, z=2.0)), attach_to=vehicle)

    # 传感器 2（新增）：32 线 LiDAR，架在车顶
    lidar_bp = bp_lib.find('sensor.lidar.ray_cast')
    lidar_bp.set_attribute('channels', '32')
    lidar_bp.set_attribute('range', '50')
    lidar_bp.set_attribute('points_per_second', '56000')
    lidar = world.spawn_actor(lidar_bp, carla.Transform(carla.Location(x=0.0, z=2.5)), attach_to=vehicle)

    # 传感器 3（新增）：GNSS
    gnss_bp = bp_lib.find('sensor.other.gnss')
    gnss = world.spawn_actor(gnss_bp, carla.Transform(carla.Location(x=0.0, z=2.0)), attach_to=vehicle)

    img_queue, lidar_queue, gnss_queue = queue.Queue(10), queue.Queue(20), queue.Queue(20)
    camera.listen(lambda img: img_queue.put(img) if not img_queue.full() else None)
    lidar.listen(lambda d: lidar_queue.put(d) if not lidar_queue.full() else None)
    gnss.listen(lambda d: gnss_queue.put(d) if not gnss_queue.full() else None)

    print('wait 2 s for sensors...')
    time.sleep(2.0)

    frames, speeds = [], []
    for i in range(args.frames):
        time.sleep(args.interval)
        v = vehicle.get_velocity()
        kmh = (v.x ** 2 + v.y ** 2 + v.z ** 2) ** 0.5 * 3.6
        speeds.append(kmh)
        rec = {'i': i, 'speed_kmh': round(kmh, 2)}
        try:
            img = img_queue.get(timeout=2)
            img.save_to_disk('%s_frame_%02d.png' % (args.out, i))
            rec['rgb'] = '%dx%d' % (img.width, img.height)
        except queue.Empty:
            rec['rgb'] = 'timeout'
        try:
            pts = lidar_queue.get(timeout=2)
            arr = np.frombuffer(pts.raw_data, dtype=np.float32).reshape(-1, 4)
            rec['lidar_points'] = int(arr.shape[0])
            rec['lidar_range_p95_m'] = round(float(np.percentile(np.linalg.norm(arr[:, :3], axis=1), 95)), 2)
        except queue.Empty:
            rec['lidar_points'] = -1
        try:
            g = gnss_queue.get(timeout=2)
            rec['gnss'] = [round(g.latitude, 6), round(g.longitude, 6), round(g.altitude, 2)]
        except queue.Empty:
            rec['gnss'] = None
        frames.append(rec)
        print(rec)

    summary = {
        'map': world.get_map().name,
        'speed_pct': args.speed_pct,
        'frames': len(frames),
        'mean_speed_kmh': round(sum(speeds) / len(speeds), 2) if speeds else None,
        'max_speed_kmh': round(max(speeds), 2) if speeds else None,
        'mean_lidar_points': round(sum(r['lidar_points'] for r in frames if r['lidar_points'] > 0) /
                                   max(1, sum(1 for r in frames if r['lidar_points'] > 0)), 1),
        'records': frames,
    }
    with open('%s_summary.json' % args.out, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print('SUMMARY', json.dumps({k: v for k, v in summary.items() if k != 'records'}, ensure_ascii=False))

    camera.stop(); lidar.stop(); gnss.stop()
    camera.destroy(); lidar.destroy(); gnss.destroy(); vehicle.destroy()
    print('done')


if __name__ == '__main__':
    main()