#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_5103320166956144949);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_614922871520517293);
void pose_H_mod_fun(double *state, double *out_8052736108059616805);
void pose_f_fun(double *state, double dt, double *out_1772961777482451125);
void pose_F_fun(double *state, double dt, double *out_1264470315446835167);
void pose_h_4(double *state, double *unused, double *out_504837883019573085);
void pose_H_4(double *state, double *unused, double *out_7298575106004904198);
void pose_h_10(double *state, double *unused, double *out_6882348679984705681);
void pose_H_10(double *state, double *unused, double *out_8618388991921738679);
void pose_h_13(double *state, double *unused, double *out_1372880186268736183);
void pose_H_13(double *state, double *unused, double *out_6733973186323060094);
void pose_h_14(double *state, double *unused, double *out_7023325220978415680);
void pose_H_14(double *state, double *unused, double *out_8065380535409275122);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}